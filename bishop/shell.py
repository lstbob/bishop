"""Subprocess helpers."""
from __future__ import annotations

import os
import signal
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


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _spawn(
    cmd: list[str], cwd: Path | None, input: str | None, timeout: int | None, env: dict | None,
    stderr: int,
) -> tuple[int, str, str]:
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        text=True,
        start_new_session=True,
        stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=stderr,
    )
    try:
        out, err = proc.communicate(input, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        out, err = proc.communicate()
        raise subprocess.TimeoutExpired(cmd, timeout, output=out, stderr=err) from None
    except BaseException:
        _kill_group(proc)
        proc.wait()
        raise
    return proc.returncode, out or "", err or ""


def run(
    cmd: list[str],
    cwd: Path | None = None,
    input: str | None = None,
    timeout: int | None = None,
    check: bool = True,
    env: dict | None = None,
) -> subprocess.CompletedProcess[str]:
    code, out, err = _spawn(cmd, cwd, input, timeout, env, subprocess.PIPE)
    if check and code != 0:
        raise CommandError(cmd, code, out, err)
    return subprocess.CompletedProcess(cmd, code, out, err)


def run_shell(
    script: str, cwd: Path, timeout: int, env: dict | None = None, base: dict[str, str] | None = None,
) -> tuple[int, str]:
    merged = {**(base if base is not None else os.environ), **(env or {})}
    try:
        code, out, _ = _spawn(["bash", "-lc", script], cwd, None, timeout, merged, subprocess.STDOUT)
    except subprocess.TimeoutExpired as exc:
        return 124, (exc.output or "") + "\n[bishop] timed out"
    return code, out
