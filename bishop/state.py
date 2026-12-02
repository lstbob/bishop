"""Run state persisted as JSON."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

STAGES = [
    "new", "triaged", "specified", "tests_written", "implemented", "gated",
    "reviewed", "pr_open", "ci_passed", "done",
]
STAGE_MIGRATION = {"planned": "specified"}
TERMINAL = {"done", "needs_human", "failed", "skipped", "closed"}


@dataclass
class RunState:
    owner: str
    repo: str
    number: int
    stage: str = "new"
    branch: str = ""
    pr: int | None = None
    review_round: int = 0
    ci_round: int = 0
    cost_usd: float = 0.0
    history: list[dict] = field(default_factory=list)
    complexity: str = "medium"
    models: dict = field(default_factory=dict)
    plan: dict = field(default_factory=dict)
    impl: dict = field(default_factory=dict)
    reviews: list[dict] = field(default_factory=list)
    gates: list[dict] = field(default_factory=list)
    node: str = ""
    visits: dict = field(default_factory=dict)
    stacks: list = field(default_factory=list)
    triage: dict = field(default_factory=dict)
    prs: dict = field(default_factory=dict)
    tests_commit: dict = field(default_factory=dict)
    test_files: dict = field(default_factory=dict)
    pending_comments: list = field(default_factory=list)
    spec_feedback: str = ""
    spec_fixes: int = 0
    iteration: int = 0
    findings_text: str = ""
    ci_fail_repo: str = ""
    claimed: bool = False
    lint_errors: list = field(default_factory=list)
    spec_posted: bool = False
    red_check: dict = field(default_factory=dict)
    red_retries: int = 0
    tests_feedback: str = ""
    started_at: str = ""
    active_seconds: float = 0.0
    resume_after: str = ""
    base: str = ""
    kind: str = ""
    e2e_branch: str = ""
    e2e_base: str = ""
    security_round: int = 0
    sync_round: int = 0
    detail: str = ""
    security_reviews: list = field(default_factory=list)
    findings_kind: str = "review"
    stop_text: str = ""
    ci_url: str = ""
    awaiting_merge: bool = False
    held_files: list = field(default_factory=list)
    status_comment: int = 0
    rated: str = ""
    sessions: dict = field(default_factory=dict)
    reviewed: dict = field(default_factory=dict)
    ci_reruns: int = 0

    def advance(self, stage: str, note: str = "") -> None:
        self.stage = stage
        self.history.append({"at": datetime.now().isoformat(timespec="seconds"), "stage": stage, "note": note})

    def reached(self, stage: str) -> bool:
        if stage not in STAGES or self.stage not in STAGES:
            return False
        return STAGES.index(self.stage) >= STAGES.index(stage)


def run_dir(workdir: Path, owner: str, repo: str, number: int) -> Path:
    return workdir / "runs" / f"{owner}__{repo}__{number}"


def load(path_dir: Path) -> RunState | None:
    path = path_dir / "state.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text())
    if "verify" in data:
        data.setdefault("gates", data["verify"])
        del data["verify"]
    data["stage"] = STAGE_MIGRATION.get(data.get("stage", "new"), data.get("stage", "new"))
    known = {f.name for f in fields(RunState)}
    return RunState(**{k: v for k, v in data.items() if k in known})


def save(state: RunState, path_dir: Path) -> None:
    path_dir.mkdir(parents=True, exist_ok=True)
    tmp = path_dir / "state.json.tmp"
    tmp.write_text(json.dumps(asdict(state), indent=2))
    os.replace(tmp, path_dir / "state.json")


def list_all(workdir: Path) -> list[RunState]:
    root = workdir / "runs"
    if not root.is_dir():
        return []
    states = []
    for child in sorted(root.iterdir()):
        loaded = load(child)
        if loaded:
            states.append(loaded)
    return states


RESUMED_BY_USER = "resumed by a person"


def resumed_at(st: RunState) -> datetime | None:
    for entry in reversed(st.history):
        if entry.get("note") == RESUMED_BY_USER:
            return datetime.fromisoformat(entry["at"]).astimezone()
    return None


def last_checkpoint(st: RunState) -> str:
    for entry in reversed(st.history):
        stage = entry.get("stage")
        if stage in STAGES:
            return stage
    return "new"


def resume_time(st: RunState) -> datetime | None:
    if not st.resume_after:
        return None
    try:
        when = datetime.fromisoformat(st.resume_after)
    except ValueError:
        return None
    return when if when.tzinfo else when.astimezone()


def acquire_lock(rd: Path) -> bool:
    import os
    rd.mkdir(parents=True, exist_ok=True)
    lock = rd / "run.lock"
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                pid = int(lock.read_text().strip() or "0")
                os.kill(pid, 0)
                return False
            except (ValueError, ProcessLookupError, PermissionError, FileNotFoundError):
                lock.unlink(missing_ok=True)
                continue
        with os.fdopen(fd, "w") as fh:
            fh.write(str(os.getpid()))
        return True
    return False


def release_lock(rd: Path) -> None:
    import os
    lock = rd / "run.lock"
    try:
        if lock.read_text().strip() == str(os.getpid()):
            lock.unlink()
    except FileNotFoundError:
        pass
