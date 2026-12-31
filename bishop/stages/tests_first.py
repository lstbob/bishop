"""Tests-first node and the tamper guard."""
from __future__ import annotations

from bishop import agent, gitops, guards, proof, shell, state
from bishop.globs import any_match
from bishop.graph import Stop


def _allowed_dirs(ctx, repo: str) -> list[str] | None:
    if repo == ctx.e2e_repo:
        return None
    dirs = [ctx.project.spec.dir]
    if ctx.e2e_configured and not ctx.e2e_repo:
        dirs.append(ctx.e2e.features_dir)
    return dirs


def _revert_non_tests(f, ctx) -> None:
    for repo, wt in ctx.writable().items():
        allowed = _allowed_dirs(ctx, repo)
        if allowed is None:
            continue
        stray = guards.non_test_changes(
            guards.changed_paths(wt),
            ctx.project.test_proof.test_globs + ctx.project.test_support_globs, allowed,
        )
        guards.revert_paths(wt, stray, lambda m: f._log(ctx.st, m))


def _lockable(ctx, repo: str, paths) -> list[str]:
    allowed = _allowed_dirs(ctx, repo)
    if allowed is None:
        return list(paths)
    production = set(guards.non_test_changes(list(paths), ctx.project.test_proof.test_globs, allowed))
    return [p for p in paths if p not in production]


def commit_tests(f, ctx, subject: str) -> bool:
    st = ctx.st
    committed = False
    for repo, wt in ctx.writable().items():
        if not guards.changed_paths(wt):
            continue
        sha = gitops.commit_all(wt, subject, "", f.cfg.commit_trailer)
        files = [
            p for p in shell.run(["git", "-C", str(wt), "show", "--name-only", "--format=", sha]).stdout.split()
            if not any_match(p, ctx.project.test_support_globs)
        ]
        st.tests_commit[repo] = sha
        st.test_files[repo] = sorted(set(st.test_files.get(repo, [])) | set(_lockable(ctx, repo, files)))
        committed = True
    return committed


def adopt_existing_tests(f, ctx) -> bool:
    st = ctx.st
    adopted = False
    for repo, wt in ctx.writable().items():
        diff = shell.run(
            ["git", "-C", str(wt), "diff", "--name-only", f"origin/{st.base or 'main'}...HEAD"], check=False
        ).stdout.split()
        tests = [p for p in diff if any_match(p, ctx.project.test_proof.test_globs)]
        if not tests:
            continue
        st.tests_commit[repo] = shell.run(["git", "-C", str(wt), "rev-parse", "HEAD"]).stdout.strip()
        st.test_files[repo] = sorted(set(st.test_files.get(repo, [])) | set(tests))
        f._log(st, f"{repo}: {len(tests)} test files are already on the branch")
        adopted = True
    return adopted


def _write_tests(f, ctx, suffix: str, log_name: str) -> list[str]:
    """Run the tests agent and return the scenarios and steps that have no proof."""
    result = f.call(
        ctx, role="tests", model=ctx.st.models["tests"], prompt="tests", schema=agent.TESTS_SCHEMA,
        log_name=log_name, read_only=False, suffix=suffix, session="tests",
    )
    if result.data.get("status") == "blocked":
        raise Stop("needs_human", "tests: " + result.data.get("summary", ""))
    _revert_non_tests(f, ctx)
    return proof.problems(ctx, result.data.get("scenario_map", []))


def _proof_feedback(problems: list[str]) -> str:
    return (
        "Every scenario needs a test, and every step of an e2e feature needs a step definition. Missing:\n\n"
        + "\n".join(f"- {p}" for p in problems)
    )


def run(f, ctx) -> str:
    st = ctx.st
    strategy = st.plan.get("test_strategy", "behaviour_change")
    if strategy == "docs_or_config" or (strategy == "refactor" and not st.plan.get("tests_to_add")):
        return "skip"
    suffix = ""
    if st.tests_feedback:
        suffix = "\n\n## Finding from bishop\n\n" + st.tests_feedback
        st.tests_feedback = ""
    f._log(st, "writing tests first")
    unproven = _write_tests(f, ctx, suffix, f"tests-{st.red_retries}")
    if unproven:
        f._log(st, f"{len(unproven)} problems with the proof of the scenarios; the tests agent runs again")
        suffix = "\n\n## Finding from bishop\n\n" + _proof_feedback(unproven)
        unproven = _write_tests(f, ctx, suffix, f"tests-{st.red_retries}-proof")
    if unproven:
        st.detail = _proof_feedback(unproven)
        raise Stop("needs_human", f"tests: {len(unproven)} problems with the proof of the scenarios: {unproven[0]}")
    subject = f"Add failing tests for #{st.number}" if strategy == "behaviour_change" else f"Add tests for #{st.number}"
    if not commit_tests(f, ctx, subject) and not st.tests_commit and not adopt_existing_tests(f, ctx):
        raise Stop("needs_human", "the tests agent produced no tests")
    state.save(st, ctx.rd)
    return "ok"


def tamper_step(f, ctx, data: dict) -> list[str]:
    st = ctx.st
    reverted: list[str] = []
    for repo, wt in ctx.writable().items():
        sha = st.tests_commit.get(repo) or guards.merge_base(wt, ctx.base_for(repo))
        locked = sorted(
            set(_lockable(ctx, repo, st.test_files.get(repo, [])))
            | set(guards.files_at(wt, sha, ctx.project.test_proof.test_globs))
        ) if sha else []
        bad = guards.tampered(wt, sha, locked) if sha else []
        if bad:
            guards.restore_tests(wt, sha, bad, lambda m: f._log(st, m))
            reverted += [f"{repo}/{p}" for p in bad]
    issues = data.get("test_issues") or []
    if issues:
        _repair(f, ctx, issues)
    return reverted


def _repair(f, ctx, issues: list[dict]) -> None:
    st = ctx.st
    listing = "\n".join(f"- `{i['file']}`: {i['reason']}" for i in issues)
    suffix = (
        "\n\n## Test issues reported by the implementer\n\n" + listing
        + "\n\nChange only the files listed above."
    )
    f.call(
        ctx, role="tests", model=st.models["tests"], prompt="tests", schema=agent.TESTS_SCHEMA,
        log_name=f"tests-repair-{st.iteration}", read_only=False, suffix=suffix, session="tests",
    )
    named = {i["file"] for i in issues}
    for repo, wt in ctx.writable().items():
        stray = [p for p in guards.changed_paths(wt) if p not in named and p in st.test_files.get(repo, [])]
        guards.revert_paths(wt, stray, lambda m: f._log(st, m))
    commit_tests(f, ctx, f"Repair tests for #{st.number}")
