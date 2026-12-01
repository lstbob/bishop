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


def _lines(workdir: Path):
    path = _path(workdir)
    if not path.is_file():
        return
    with _lock:
        lines = path.read_text().splitlines()
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            yield entry


def _entries(workdir: Path):
    for entry in _lines(workdir):
        try:
            at, cost = str(entry["at"]), float(entry["cost_usd"])
        except (KeyError, TypeError, ValueError):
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


def _number(entry: dict, name: str) -> float:
    try:
        return float(entry.get(name) or 0)
    except (TypeError, ValueError):
        return 0.0


def breakdown(workdir: Path, key: str) -> list[dict]:
    rows: dict[str, dict] = {}
    for entry in _lines(workdir):
        name = str(entry.get(key, ""))
        row = rows.setdefault(name, {
            "key": name, "calls": 0, "cost": 0.0, "cache_write": 0, "cache_read": 0, "output": 0, "turns": 0,
        })
        row["calls"] += 1
        row["cost"] += _number(entry, "cost_usd")
        row["cache_write"] += int(_number(entry, "cache_write_tokens"))
        row["cache_read"] += int(_number(entry, "cache_read_tokens"))
        row["output"] += int(_number(entry, "output_tokens"))
        row["turns"] += int(_number(entry, "turns"))
    return sorted(rows.values(), key=lambda row: row["cost"], reverse=True)
