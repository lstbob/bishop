"""Pure helpers for review findings."""
from __future__ import annotations

SEVERITY_ORDER = ["blocker", "major", "minor", "nit"]


def _rank(finding: dict) -> int:
    sev = finding.get("severity")
    return SEVERITY_ORDER.index(sev) if sev in SEVERITY_ORDER else len(SEVERITY_ORDER)


FINDINGS_ACCEPTED_LABEL = "bishop:findings-accepted"


def open_findings_text(title: str, count: int, rounds: int) -> str:
    noun, verb, them = ("finding", "is", "it") if count == 1 else ("findings", "are", "them")
    return (
        f"{title}: {count} {noun} {verb} still open after round {rounds}; "
        f"add the label bishop:retry to let bishop try again, or {FINDINGS_ACCEPTED_LABEL} to accept {them}"
    )


def actionable(findings: list[dict], fix_severities: list[str]) -> list[dict]:
    return sorted((f for f in findings if f.get("severity") in fix_severities), key=_rank)


def _location(finding: dict) -> str:
    file = finding.get("file", "")
    line = finding.get("line", 0) or 0
    return f"{file}:{line}" if line > 0 else file


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def security_actionable(findings: list[dict], fix_severities: list[str]) -> list[dict]:
    return actionable(findings, sorted({*fix_severities, "blocker", "major"}))


def render_markdown(review: dict, round_no: int, model: str, title: str = "bishop review") -> str:
    findings = review.get("findings", [])
    lines = [
        f"### {title} — round {round_no} ({model})",
        "",
        f"**Verdict:** {review.get('verdict', '')} · {len(findings)} finding(s)",
        "",
        review.get("summary", ""),
        "",
    ]
    lines += _findings_table(findings)
    return "\n".join(lines) + "\n"


def render_security_section(review: dict) -> str:
    findings = review.get("findings", [])
    lines = [
        "## Security review",
        "",
        f"**Verdict:** {review.get('verdict', '')} · {len(findings)} finding(s)",
        "",
    ]
    return "\n".join(lines + _findings_table(findings))


def _findings_table(findings: list[dict]) -> list[str]:
    lines: list[str] = []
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
    return lines


def render_fix_list(findings: list[dict]) -> str:
    out = []
    for i, f in enumerate(findings, 1):
        out.append(
            f"{i}. [{f.get('severity', '')}] {_location(f)} — {f.get('title', '')}: "
            f"{f.get('detail', '')}. Suggested fix: {f.get('fix', '')}"
        )
    return "\n".join(out)


def render_gates_table(entries: list[dict]) -> str:
    rows: list[list[str]] = []
    index: dict[str, int] = {}
    totals: dict[str, float] = {}
    failed: set[str] = set()
    for entry in entries:
        name = entry.get("gate", "verify")
        if "status" in entry:
            detail = entry.get("detail") or entry.get("reason", "")
            result = f"{entry['status']}: {detail}" if detail else entry["status"]
            seconds = entry.get("seconds")
            shown = "-" if entry["status"] == "skipped" or seconds is None else f"{round(seconds)} s"
            rows.append([name, result, shown])
            continue
        if name not in index:
            index[name] = len(rows)
            rows.append([name, "pass", "0 s"])
            totals[name] = 0.0
        totals[name] += entry.get("seconds", 0) or 0
        if entry.get("code", 0) != 0:
            failed.add(name)
        row = rows[index[name]]
        row[1] = "fail" if name in failed else "pass"
        row[2] = f"{round(totals[name])} s"
    lines = ["**bishop gates**", ""]
    if not rows:
        lines.append("No gates for this repo.")
        return "\n".join(lines)
    lines += ["| Gate | Result | Time |", "|---|---|---|"]
    lines += [f"| {_cell(a)} | {_cell(b)} | {c} |" for a, b, c in rows]
    return "\n".join(lines)


def _norm(path: str) -> str:
    path = path.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path.lstrip("/")


def filter_findings(
    findings: list[dict], changed: dict[str, list[str]]
) -> tuple[list[dict], list[dict]]:
    kept: list[dict] = []
    dropped: list[dict] = []
    for finding in findings:
        target = _norm(finding.get("file", ""))
        if finding.get("severity") == "blocker":
            kept.append(finding)
        elif target and any(
            target == _norm(p) or target == f"{repo}/{_norm(p)}" or target.endswith(f"/{repo}/{_norm(p)}")
            for repo, paths in changed.items() for p in paths
        ):
            kept.append(finding)
        else:
            dropped.append(finding)
    return kept, dropped
