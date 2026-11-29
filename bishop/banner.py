"""The bishop logo for terminal output."""
import os
import sys
from pathlib import Path


def logo() -> str:
    return Path(__file__).with_name("logo.ans").read_text(encoding="utf-8")


def print_logo(stream=None) -> bool:
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR") or not stream.isatty():
        return False
    stream.write(logo())
    stream.flush()
    return True
