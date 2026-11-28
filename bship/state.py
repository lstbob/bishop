"""Run state persisted as JSON."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

STAGES = ["new", "planned", "implemented", "pr_open", "reviewed", "ci_passed", "done"]
TERMINAL = {"done", "needs_human", "failed", "skipped"}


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
    return RunState(**data)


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
