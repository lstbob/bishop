"""Pure helpers for review findings."""
from __future__ import annotations

SEVERITY_ORDER = ["blocker", "major", "minor", "nit"]


def _rank(finding: dict) -> int:
    sev = finding.get("severity")
    return SEVERITY_ORDER.index(sev) if sev in SEVERITY_ORDER else len(SEVERITY_ORDER)


def actionable(findings: list[dict], fix_severities: list[str]) -> list[dict]:
    return sorted((f for f in findings if f.get("severity") in fix_severities), key=_rank)


def has_blocking(findings: list[dict]) -> bool:
    return any(f.get("severity") in ("blocker", "major") for f in findings)


def _location(finding: dict) -> str:
    file = finding.get("file", "")
    line = finding.get("line", 0) or 0
    return f"{file}:{line}" if line > 0 else file


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def render_markdown(review: dict, round_no: int, model: str) -> str:
    findings = review.get("findings", [])
    lines = [
        f"### bship review — round {round_no} ({model})",
        "",
        f"**Verdict:** {review.get('verdict', '')} · {len(findings)} finding(s)",
        "",
        review.get("summary", ""),
        "",
    ]
    if findings:
        lines += ["| Severity | Location | Finding |", "|---|---|---|"]
        for f in findings:
            loc = _cell(_location(f))
            lines.append(
                f"| {_cell(f.get('severity', ''))} | `{loc}` | "
                f"**{_cell(f.get('title', ''))}** — {_cell(f.get('detail', ''))} |"
            )
    else:
        lines.append("No findings.")
    return "\n".join(lines) + "\n"


def render_fix_list(findings: list[dict]) -> str:
    out = []
    for i, f in enumerate(findings, 1):
        out.append(
            f"{i}. [{f.get('severity', '')}] {_location(f)} — {f.get('title', '')}: "
            f"{f.get('detail', '')}. Suggested fix: {f.get('fix', '')}"
        )
    return "\n".join(out)
