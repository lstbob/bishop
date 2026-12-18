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
    r"(?s)-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
    r"sk-[A-Za-z0-9_-]{32,}",
    r"(?i)(password|secret|api[_-]?key|token)\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']",
    r"(?i)aws_secret_access_key\s*[:=]\s*[\"']?[A-Za-z0-9/+=]{40}",
)]
SECRET_PATTERNS = STRICT_PATTERNS + LOOSE_PATTERNS
VALUE_PATTERNS = [re.compile(p) for p in (
    r"(?i)(\"(?:password|passwd|secret|client[_-]?secret|api[_-]?key|access[_-]?token|refresh[_-]?token|token)\"\s*:\s*\")[^\"]{4,}(\")",
    r"(?i)(\b(?:password|passwd|pwd|secret|api[_-]?key|token)\s*[:=]\s*)(?![\"'\s])[^\s\"',;]{6,}()",
    r"([a-zA-Z][a-zA-Z0-9+.-]*://[^\s:/@]+:)[^\s@/]+(@)",
)]
REDACT_ONLY_PATTERNS = [re.compile(p) for p in (
    r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*",
    r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
)]
MASK = "[redacted]"
MIN_VALUE = 8


def redact(text: str) -> str:
    if not text:
        return text
    for name in ALL_SECRETS:
        value = os.environ.get(name, "")
        if len(value) >= MIN_VALUE:
            text = text.replace(value, MASK)
    for pattern in SECRET_PATTERNS + REDACT_ONLY_PATTERNS:
        text = pattern.sub(MASK, text)
    for pattern in VALUE_PATTERNS:
        text = pattern.sub(lambda m: m.group(1) + MASK + m.group(2), text)
    return text
