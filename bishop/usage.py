"""Claude usage snapshots and the pause gate."""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Iterator

from bishop.shell import tail

LABELS = {"five_hour": "5-hour", "seven_day": "7-day"}
APPROVAL_HOURS = 5


@dataclass
class Window:
    name: str
    utilization: float
    resets_at: int = 0


@dataclass
class Snapshot:
    at: str
    windows: list[Window]

    def highest(self) -> Window | None:
        return max(self.windows, key=lambda w: w.utilization, default=None)

    def current(self, now: datetime) -> Snapshot:
        live = [w for w in self.windows if not w.resets_at or w.resets_at > now.timestamp()]
        return Snapshot(self.at, live)


@dataclass
class Gate:
    status: str
    window: str
    utilization: float
    resets_at: int
    reason: str
    changed: bool
    previous: str


def label(name: str) -> str:
    return LABELS.get(name, name)


def _pct(value: float) -> int:
    return round(value * 100)


def _now_iso(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def _parse_time(text: str) -> datetime | None:
    try:
        when = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else when.astimezone()


def _window(name: str, info: dict) -> Window | None:
    try:
        return Window(name, float(info["utilization"]), int(info.get("resetsAt") or 0))
    except (KeyError, TypeError, ValueError):
        return None


def parse_stream(text: str) -> Snapshot | None:
    found = None
    for line in (text or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "rate_limit_event":
            found = event.get("rate_limit_info")
    if not isinstance(found, dict):
        return None
    windows = []
    unified = found.get("unifiedWindows")
    for name, info in (unified.items() if isinstance(unified, dict) else []):
        win = _window(name, info) if isinstance(info, dict) else None
        if win:
            windows.append(win)
    return Snapshot(_now_iso(datetime.now().astimezone()), windows)


def save_snapshot(workdir: Path, snap: Snapshot) -> None:
    workdir.mkdir(parents=True, exist_ok=True)
    _write_json(workdir / "usage.json", {"at": snap.at, "windows": [asdict(w) for w in snap.windows]})


def load_snapshot(workdir: Path) -> Snapshot | None:
    try:
        data = json.loads((workdir / "usage.json").read_text())
        windows = [Window(w["name"], float(w["utilization"]), int(w.get("resets_at") or 0)) for w in data["windows"]]
        return Snapshot(str(data["at"]), windows)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def age_minutes(snap: Snapshot, now: datetime) -> float:
    when = _parse_time(snap.at)
    if when is None:
        return float("inf")
    return max(0.0, (now - when).total_seconds() / 60)


def has_expired_window(snap: Snapshot | None, now: datetime) -> bool:
    return snap is not None and any(w.resets_at and w.resets_at <= now.timestamp() for w in snap.windows)


def is_old(snap: Snapshot | None, now: datetime, minutes: int) -> bool:
    return snap is None or age_minutes(snap, now) >= minutes


def probe(claude_bin: str, cwd: Path, timeout: int = 120, log=None) -> Snapshot | None:
    cmd = [
        claude_bin, "-p", "--model", "haiku", "--output-format", "stream-json", "--verbose",
        "--no-session-persistence",
    ]
    say = log or (lambda msg: None)
    try:
        cwd.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            cmd, cwd=cwd, input="Reply with OK.", timeout=timeout, text=True, capture_output=True,
        )
    except Exception as exc:
        say(f"usage probe failed: {type(exc).__name__}: {exc}")
        return None
    snap = parse_stream(proc.stdout or "")
    if snap is None:
        output = "\n".join(t for t in (proc.stderr, proc.stdout) if t)
        say(f"usage probe found no rate_limit_event (exit {proc.returncode}): {tail(output, 5)}")
    return snap


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, path)


def read_pause(workdir: Path) -> dict:
    try:
        data = json.loads((workdir / "pause.json").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_pause(workdir: Path, data: dict) -> None:
    workdir.mkdir(parents=True, exist_ok=True)
    _write_json(workdir / "pause.json", data)


@contextmanager
def _locked(workdir: Path) -> Iterator[None]:
    workdir.mkdir(parents=True, exist_ok=True)
    with (workdir / "pause.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def update_pause(workdir: Path, change: Callable[[dict], None]) -> dict:
    with _locked(workdir):
        data = read_pause(workdir)
        change(data)
        write_pause(workdir, data)
        return data


def evaluate(
    workdir: Path, snap: Snapshot | None, pause_at: float, warn_at: float, now: datetime,
) -> Gate:
    with _locked(workdir):
        return _evaluate(workdir, snap, pause_at, warn_at, now)


def _evaluate(
    workdir: Path, snap: Snapshot | None, pause_at: float, warn_at: float, now: datetime,
) -> Gate:
    data = read_pause(workdir)
    previous = str(data.get("status", ""))
    approved = _parse_time(data.get("approved_until", ""))
    top = snap.current(now).highest() if snap else None
    window, utilization, resets_at = "", 0.0, 0
    if data.get("manual"):
        status, reason = "paused", "paused by the user"
    elif approved and approved > now:
        status, reason = "approved", f"approved until {approved:%H:%M}"
    elif top is None:
        status, reason = "ok", "no usage data"
    else:
        window, utilization, resets_at = top.name, top.utilization, top.resets_at
        base = f"Claude usage is at {_pct(top.utilization)}% of the {label(top.name)} limit"
        if top.utilization >= pause_at:
            status = "paused"
            reason = f"{base} (bishop pauses at {_pct(pause_at)}%)"
        elif top.utilization >= warn_at:
            status = "warn"
            reason = f"{base} (warning at {_pct(warn_at)}%, pause at {_pct(pause_at)}%)"
        else:
            status, reason = "ok", base
    changed = status != previous
    out = {
        "status": status, "window": window, "utilization": utilization,
        "resets_at": resets_at, "reason": reason,
        "since": _now_iso(now) if changed else data.get("since", _now_iso(now)),
        "manual": bool(data.get("manual")),
        "notified_refs": list(data.get("notified_refs", [])),
    }
    if approved and approved > now:
        out["approved_until"] = data["approved_until"]
    write_pause(workdir, out)
    return Gate(status, window, utilization, resets_at, reason, changed, previous)


def approve(workdir: Path, now: datetime) -> datetime | None:
    with _locked(workdir):
        return _approve(workdir, now)


def _approve(workdir: Path, now: datetime) -> datetime | None:
    data = read_pause(workdir)
    if data.get("manual"):
        data.pop("approved_until", None)
        data.update({
            "manual": False, "status": "ok", "reason": "the manual pause is removed", "since": _now_iso(now),
        })
        write_pause(workdir, data)
        return None
    resets_at = int(data.get("resets_at") or 0)
    until = datetime.fromtimestamp(resets_at).astimezone() if resets_at > now.timestamp() else None
    until = until or now + timedelta(hours=APPROVAL_HOURS)
    data.update({
        "manual": False, "status": "approved", "approved_until": _now_iso(until),
        "reason": f"approved until {until:%H:%M}", "since": _now_iso(now),
    })
    write_pause(workdir, data)
    return until


def pause(workdir: Path, now: datetime) -> None:
    def change(data: dict) -> None:
        data.update({
            "manual": True, "status": "paused", "reason": "paused by the user", "since": _now_iso(now),
        })

    update_pause(workdir, change)
