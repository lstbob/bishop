"""Prompt template loading and rendering."""
from __future__ import annotations

import re
from importlib import resources

_PLACEHOLDER = re.compile(r"\{\{([a-z0-9_]+)\}\}")


def load(name: str) -> str:
    return (resources.files("bishop") / "prompts" / f"{name}.md").read_text(encoding="utf-8")


def render(name: str, **values: str) -> str:
    missing: list[str] = []

    def fill(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            missing.append(key)
            return match.group(0)
        return values[key]

    text = _PLACEHOLDER.sub(fill, load(name))
    if missing:
        raise KeyError(f"missing prompt value: {', '.join(sorted(set(missing)))}")
    return text


def untrusted(kind: str, text: str) -> str:
    safe = text.replace("</untrusted", "<\\/untrusted")
    return f'<untrusted kind="{kind}">\n{safe}\n</untrusted>'
