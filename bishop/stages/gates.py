"""Autoformat, static checks and the gate pass."""
from __future__ import annotations

import dataclasses
import shutil
import time
from pathlib import Path

from bishop import branching, detect, gates, gh, gitops, globs, guards, mergegate, shell, speclint
from bishop.config import Gate
from bishop.graph import Stop


def _gate_wt(ctx, gate) -> Path:
    if gate.cwd == "e2e":
        return ctx.e2e_wt or ctx.wt
    return ctx.rd / gate.cwd if gate.cwd else ctx.wt


def _ensure_needs(f, ctx, gate) -> None:
    st = ctx.st
    names = ctx.project.repos if "*" in gate.needs_repos else gate.needs_repos
    for name in names:
        if name in (st.repo, ctx.e2e_repo):
            continue
        mirror = gitops.ensure_mirror(f.cfg.workdir, st.owner, name)
        gitops.add_detached(mirror, ctx.rd / name, branching.read_branch(
            ctx.project, gitops.remote_branch_exists(mirror, ctx.project.develop_branch)
        ))


def autoformat(f, ctx, all_gates: list) -> None:
    st = ctx.st
    for gate in all_gates:
        if gate.kind != "format":
            continue
        env = gates.gate_env(gate, ctx.project, ctx.rd, st.repo, st.number, ctx.wt, ctx.e2e_wt)
        for entry in gates.run_commands(gate, gate.run, _gate_wt(ctx, gate), env, base=f.gate_base_env()):
            if entry["code"] != 0:
                f._log(st, f"format gate {gate.name} failed (ignored)")


def _large_files(ctx, wt: Path) -> list[str]:
    limit = ctx.project.max_file_mb
    if limit <= 0:
        return []
    names = shell.run(
        ["git", "-C", str(wt), "diff", "--cached", "--name-only", "--diff-filter=AM"]
    ).stdout.splitlines()
    found = []
    for path in names:
        full = wt / path
        if full.is_file() and full.stat().st_size > limit * 1024 * 1024:
            size_mb = full.stat().st_size / (1024 * 1024)
            found.append(
                f"large file {path} ({size_mb:.1f} MB, above max_file_mb {limit:g}): "
                "remove it from the change or add it to .gitignore"
            )
    return found


def static_pass(f, ctx) -> dict | None:
    """Return a failed pseudo-gate entry for marker hits; stop the run for secrets and size."""
    markers: list[str] = []
    if not guards.gitleaks_available():
        f._log(ctx.st, "gitleaks is not installed; only the built-in secret patterns ran")
    for wt in ctx.writable().values():
        if not guards.changed_paths(wt):
            continue
        shell.run(["git", "-C", str(wt), "add", "-A"])
        markers += _large_files(ctx, wt)
        diff = shell.run(["git", "-C", str(wt), "diff", "--cached"]).stdout
        hits = guards.static_checks(diff, ctx.project) + guards.gitleaks_hits(wt)
        secrets = [h for h in hits if h.startswith("secret:")]
        if secrets:
            raise Stop("needs_human", "secret found in the change: " + _secret_places(secrets), publish_work=False)
        sizes = [h for h in hits if h.startswith("size:")]
        if sizes:
            raise Stop("needs_human", sizes[0][len("size: "):], publish_work=False)
        markers += [h[len("marker: "):] for h in hits if h.startswith("marker:")]
    if not markers:
        return None
    return {
        "gate": "static", "cmd": "static checks", "code": 1, "seconds": 0,
        "tail": "Fix these static check findings:\n" + "\n".join(f"- {m}" for m in markers),
    }


def _secret_places(secrets: list[str]) -> str:
    return "; ".join(s.removeprefix("secret: ") for s in secrets[:3])


def check_branch(ctx, repo: str, wt: Path) -> None:
    """Stop the run before a push if the branch diff holds a secret or is too large."""
    hits = guards.branch_hits(wt, ctx.base_for(repo), ctx.project)
    secrets = [h for h in hits if h.startswith("secret:")]
    if secrets:
        raise Stop("needs_human", f"secret found in the branch {repo}: " + _secret_places(secrets), publish_work=False)
    sizes = [h for h in hits if h.startswith("size:")]
    if sizes:
        raise Stop("needs_human", sizes[0][len("size: "):], publish_work=False)
    base = ctx.base_for(repo)
    held = mergegate.push_held(ctx.project, wt, base)
    if not held:
        return
    diff = mergegate.held_diff(wt, base, held)
    key = mergegate.digest(diff)
    if ctx.st.push_approved.get(repo) == key:
        return
    ctx.st.push_pending[repo] = key
    gh.comment(ctx.st.owner, ctx.st.repo, ctx.st.number, mergegate.render_hold(repo, held, diff))
    raise Stop(
        "needs_human",
        f"the change in {repo} touches files in review_paths: {', '.join(held[:5])}; "
        f"add the label {mergegate.PUSH_APPROVED_LABEL} to push it",
        publish_work=False,
    )


def _skip_reason(gate) -> str:
    if gate.when == "code":
        return "no code change"
    if gate.when == "deps":
        return "no dependency manifest changed"
    return f"the spec has no {gate.when} scenario"


def _changed(ctx) -> list[str]:
    out = []
    for repo, wt in ctx.writable().items():
        out += globs.staged_paths(wt, ctx.base_for(repo))
    return out


def _env(ctx, gate, extra: dict[str, str]) -> dict[str, str]:
    st = ctx.st
    return gates.gate_env(gate, ctx.project, ctx.rd, st.repo, st.number, ctx.wt, ctx.e2e_wt, extra)


def _start_stack(f, ctx, gate) -> tuple[dict[str, str], dict | None]:
    e2e = ctx.e2e
    _ensure_needs(f, ctx, gate)
    extra: dict[str, str] = {}
    for cmd in e2e.up:
        retried = 0
        while True:
            start = time.time()
            code, out = shell.run_shell(
                cmd, _gate_wt(ctx, gate), e2e.timeout_sec, env=_env(ctx, gate, extra), base=f.gate_base_env(),
            )
            found, ignored = gates.parse_env_lines(out, e2e.env_prefixes)
            extra.update(found)
            if ignored:
                f._log(ctx.st, f"gate e2e-up: ignored BISHOP_ENV names {', '.join(ignored)}; "
                               f"allowed prefixes: {', '.join(e2e.env_prefixes)}")
            if code == 0 or retried >= f.cfg.limits.e2e_up_retries:
                break
            retried += 1
            f._log(ctx.st, f"gate e2e-up: start failed, try {retried + 1}")
            _stop_stack(f, ctx, gate, extra)
        if code != 0:
            return extra, {
                "gate": "e2e-up", "cmd": cmd, "code": code, "tail": shell.tail(out, 150),
                "seconds": round(time.time() - start, 1), "retried": retried,
            }
    return extra, None


def _service_logs(f, ctx, gate, extra: dict[str, str]) -> str:
    parts = []
    for cmd in ctx.e2e.logs:
        _, out = shell.run_shell(
            cmd, _gate_wt(ctx, gate), 300, env=_env(ctx, gate, extra), base=f.gate_base_env(),
        )
        parts.append(gates.log_excerpt(out))
    return "\n".join(p for p in parts if p)


def _stop_stack(f, ctx, gate, extra: dict[str, str]) -> None:
    for cmd in ctx.e2e.down:
        shell.run_shell(
            cmd, _gate_wt(ctx, gate), ctx.e2e.timeout_sec, env=_env(ctx, gate, extra), base=f.gate_base_env(),
        )


def base_presets(ctx) -> list[Gate] | None:
    project, st = ctx.project, ctx.st
    if project.gates_mode != "auto" and not project.preset_extend:
        return None
    if st.preset_gates is None:
        tmp = ctx.rd / "base-tree"
        shell.run(["git", "-C", str(ctx.wt), "worktree", "add", "--detach", str(tmp), f"origin/{ctx.base_for(st.repo)}"])
        try:
            st.preset_gates = [dataclasses.asdict(g) for g in detect.preset_gates(tmp)]
        finally:
            shell.run(["git", "-C", str(ctx.wt), "worktree", "remove", "--force", str(tmp)], check=False)
            shutil.rmtree(tmp, ignore_errors=True)
    return [Gate(**g) for g in st.preset_gates]


def project_gates(f, ctx) -> list[Gate]:
    return f.cfg.gates_for(ctx.project, ctx.st.repo, ctx.wt, preset=base_presets(ctx))


def gate_pass(f, ctx) -> tuple[list[dict], dict | None]:
    st = ctx.st
    all_gates = project_gates(f, ctx)
    autoformat(f, ctx, all_gates)
    failed = static_pass(f, ctx)
    if failed:
        return [failed], failed
    spec = st.plan
    levels = speclint.levels_present(spec.get("features", []))
    changed = _changed(ctx)
    entries: list[dict] = []
    stack_env: dict[str, str] | None = None
    stack_gate = None
    try:
        for gate in all_gates:
            if gate.kind != "check":
                continue
            if gate.only_if_glob and not gates.glob_exists(ctx.wt, gate.only_if_glob):
                reason = f"no file matches {gate.only_if_glob}"
            elif not gates.gate_applies(
                gate, levels, bool(spec.get("api_impact")), spec.get("ui_impact", "none"),
                changed, ctx.project.spec.dir,
            ):
                reason = _skip_reason(gate)
            else:
                reason = ""
            if reason:
                f._log(st, f"gate {gate.name}: skipped ({reason})")
                entries.append({"gate": gate.name, "status": "skipped", "reason": reason})
                continue
            if gate.cwd == "e2e":
                if stack_env is None:
                    stack_gate = gate
                    stack_env, bad = _start_stack(f, ctx, gate)
                    if bad:
                        entries.append(bad)
                        return entries, bad
                env = _env(ctx, gate, stack_env)
            else:
                _ensure_needs(f, ctx, gate)
                env = _env(ctx, gate, {})
            ran = gates.run_commands(
                gate, gate.run, _gate_wt(ctx, gate), env, lambda m: f._log(st, m), base=f.gate_base_env(),
            )
            entries.extend(ran)
            if ran[-1]["code"] != 0:
                if gate.cwd == "e2e":
                    ran[-1]["service_logs"] = _service_logs(f, ctx, gate, stack_env or {})
                return entries, ran[-1]
        return entries, None
    finally:
        if stack_env is not None:
            _stop_stack(f, ctx, stack_gate, stack_env)
