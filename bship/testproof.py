"""Red/green proof that new tests fail on the base branch."""
from __future__ import annotations

import fnmatch
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from bship import gates as gates_mod
from bship import gitops, shell
from bship.config import Config, Project, TestProof


@dataclass
class ProofResult:
    status: str
    detail: str
    seconds: float


def glob_match(path: str, pattern: str) -> bool:
    if fnmatch.fnmatch(path, pattern):
        return True
    return pattern.startswith("**/") and fnmatch.fnmatch(path, pattern[3:])


def _any_match(path: str, patterns: list[str]) -> bool:
    return any(glob_match(path, p) for p in patterns)


def changed_files(wt: Path, base: str) -> list[tuple[str, str]]:
    out = shell.run(["git", "-C", str(wt), "diff", "--name-status", f"origin/{base}...HEAD"]).stdout
    files = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            files.append((parts[0][:1], parts[-1]))
    return files


def classify(files: list[tuple[str, str]], proof: TestProof) -> tuple[list[str], list[str]]:
    tests: list[str] = []
    code: list[str] = []
    for status, path in files:
        if status not in ("A", "M", "R"):
            continue
        if _any_match(path, proof.test_globs):
            tests.append(path)
        elif _any_match(path, proof.code_globs):
            code.append(path)
    return tests, code


def _link_siblings(rd: Path, repo: str, proof_dir: Path) -> list[Path]:
    links = []
    for entry in sorted(rd.iterdir()):
        if entry.name in (repo, ".proof") or not (entry / ".git").exists():
            continue
        link = proof_dir / entry.name
        if not link.exists() and not link.is_symlink():
            os.symlink(entry, link)
            links.append(link)
    return links


def run_proof(cfg: Config, project: Project, ctx, log=None) -> ProofResult:
    """ctx needs the attributes st, wt and rd."""
    start = time.time()
    st, rd, wt = ctx.st, ctx.rd, ctx.wt
    proof = project.test_proof
    base = project.default_branch

    def done(status: str, detail: str) -> ProofResult:
        return ProofResult(status, detail, round(time.time() - start, 1))

    if proof.mode == "off":
        return done("skipped", "test proof is off")
    strategy = st.plan.get("test_strategy", "behaviour_change")
    if strategy != "behaviour_change":
        return done("skipped", f"plan says {strategy}")
    gates = [g for g in cfg.gates_for(project, st.repo) if g.name == proof.gate]
    if not gates:
        return done("skipped", f"no {proof.gate} gate for this repo")
    tests, code = classify(changed_files(wt, base), proof)
    if code and not tests:
        return done("fail", "the change has no new or changed tests")
    if not code:
        return done("skipped", "no code files changed")

    mirror = gitops.mirror_path(cfg.workdir, st.owner, st.repo)
    proof_dir = rd / ".proof"
    base_wt = proof_dir / st.repo
    links: list[Path] = []
    try:
        gitops.remove_worktree(mirror, base_wt)
        gitops.add_detached(mirror, base_wt, base)
        for rel in tests:
            dst = base_wt / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(wt / rel, dst)
        links = _link_siblings(rd, st.repo, proof_dir)
        for gate in gates:
            env = gates_mod.gate_env(gate, project, rd, st.repo, st.number, base_wt)
            entries = gates_mod.run_commands(gate, base_wt, env, log)
            last = entries[-1]
            if last["code"] == 124:
                return done("fail", f"the proof run timed out on {base}")
            if last["code"] != 0:
                return done(
                    "pass",
                    f"{len(tests)} changed test file(s) fail on {base} and pass on the branch",
                )
        return done("fail", f"the new tests pass on {base} without the change: {', '.join(tests[:5])}")
    finally:
        for link in links:
            link.unlink(missing_ok=True)
        gitops.remove_worktree(mirror, base_wt)
