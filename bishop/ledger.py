"""Append-only ledger of agent call costs."""
from __future__ import annotations

import json
import threading
from datetime import date
from pathlib import Path

_lock = threading.Lock()


def _path(workdir: Path) -> Path:
    return workdir / "ledger.jsonl"


def append(workdir: Path, entry: dict) -> None:
    line = json.dumps(entry, sort_keys=True)
    with _lock:
        workdir.mkdir(parents=True, exist_ok=True)
        with _path(workdir).open("a") as handle:
            handle.write(line + "\n")


def _entries(workdir: Path):
    path = _path(workdir)
    if not path.is_file():
        return
    with _lock:
        lines = path.read_text().splitlines()
    for line in lines:
        try:
            entry = json.loads(line)
            at, cost = str(entry["at"]), float(entry["cost_usd"])
        except (ValueError, KeyError, TypeError):
            continue
        yield at, str(entry.get("ref", "")), cost


def spent(workdir: Path, day: date) -> float:
    prefix = day.isoformat()
    return sum(cost for at, _ref, cost in _entries(workdir) if at.startswith(prefix))


def summary(workdir: Path) -> dict:
    by_ref: dict[str, float] = {}
    total = 0.0
    today = 0.0
    prefix = date.today().isoformat()
    for at, ref, cost in _entries(workdir):
        total += cost
        by_ref[ref] = by_ref.get(ref, 0.0) + cost
        if at.startswith(prefix):
            today += cost
    return {"today": today, "total": total, "by_ref": by_ref}
