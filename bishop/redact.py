"""Mask secrets in text that bishop posts."""
from __future__ import annotations

import os
import re

from bishop.env import ALL_SECRETS

STRICT_PATTERNS = [re.compile(p) for p in (
    r"AKIA[0-9A-Z]{16}",
    r"gh[pousr]_[A-Za-z0-9]{36,}",
    r"github_pat_[A-Za-z0-9_]{22,}",
    r"xox[baprs]-[A-Za-z0-9-]{10,}",
    r"sk-ant-[A-Za-z0-9_-]{20,}",
)]
LOOSE_PATTERNS = [re.compile(p) for p in (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"sk-[A-Za-z0-9]{32,}",
    r"(?i)(password|secret|api[_-]?key|token)\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']",
)]
SECRET_PATTERNS = STRICT_PATTERNS + LOOSE_PATTERNS
MASK = "[redacted]"
MIN_VALUE = 8


def redact(text: str) -> str:
    if not text:
        return text
    for name in ALL_SECRETS:
        value = os.environ.get(name, "")
        if len(value) >= MIN_VALUE:
            text = text.replace(value, MASK)
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(MASK, text)
    return text
