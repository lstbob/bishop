"""Subprocess helpers."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


def tail(text: str, lines: int) -> str:
    parts = text.splitlines()
    return "\n".join(parts[-lines:])


class CommandError(RuntimeError):
    def __init__(self, cmd: list[str] | str, code: int, out: str, err: str):
        joined = cmd if isinstance(cmd, str) else " ".join(cmd)
        short = joined[:200]
        super().__init__(f"command failed ({code}): {short}\n{tail(err or out, 40)}")
        self.cmd = cmd
        self.code = code
        self.out = out
        self.err = err


def run(
    cmd: list[str],
    cwd: Path | None = None,
    input: str | None = None,
    timeout: int | None = None,
    check: bool = True,
    env: dict | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        input=input,
        timeout=timeout,
        env=env,
        text=True,
        capture_output=True,
    )
    if check and proc.returncode != 0:
        raise CommandError(cmd, proc.returncode, proc.stdout or "", proc.stderr or "")
    return proc


def run_shell(
    script: str, cwd: Path, timeout: int, env: dict | None = None
) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["bash", "-lc", script],
            cwd=cwd,
            timeout=timeout,
            env={**os.environ, **env} if env else None,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout
        if isinstance(out, bytes):
            out = out.decode(errors="replace")
        return 124, (out or "") + "\n[bishop] timed out"
    return proc.returncode, proc.stdout or ""
