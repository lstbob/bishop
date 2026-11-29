"""Pure renderers for pull request bodies."""
from __future__ import annotations

from bishop import review, speclint

HOTFIX_NOTE = "After the merge, merge main back into develop (git flow hotfix)."
LEVEL_GATES = {"unit": "unit", "api": "e2e-api", "ui": "e2e-ui"}


def level_results(entries: list[dict]) -> dict[str, str]:
    results = {}
    for level, gate in LEVEL_GATES.items():
        ran = [
            e for e in entries
            if "code" in e and (e.get("gate") == gate or str(e.get("gate", "")).endswith(":" + gate))
        ]
        if any(e["code"] != 0 for e in ran):
            results[level] = "fail"
        elif ran:
            results[level] = "pass"
        else:
            results[level] = "skipped"
    return results


def render_issue_pr_body(
    *, impl_body: str, number: int, reqs: list[dict], features: list[dict], entries: list[dict],
    outside: list[str], companion: str, e2e_configured: bool, footer: str,
    security: dict | None = None, hotfix: bool = False,
) -> str:
    rows = speclint.traceability(reqs, features)
    parts = [impl_body.strip(), f"Closes #{number}"]
    if companion:
        parts.append(f"Companion PR: {companion}")
    parts.append("## Requirements (EARS)\n\n" + speclint.render_requirements(reqs))
    parts.append(
        "## Traceability\n\n" + speclint.render_traceability(rows, level_results(entries))
    )
    gates = review.render_gates_table(entries).replace("**bishop gates**", "## Gates", 1)
    parts.append(gates)
    if security:
        parts.append(review.render_security_section(security))
    if not e2e_configured:
        parts.append("e2e not configured")
    if outside:
        parts.append("## Files outside the plan\n\n" + "\n".join(f"- `{p}`" for p in outside))
    parts.append("---\n" + footer)
    if hotfix:
        parts.append(HOTFIX_NOTE)
    return "\n\n".join(parts)


def render_e2e_pr_body(
    *, owner: str, repo: str, number: int, features: list[dict], companion: str, footer: str
) -> str:
    listing = "\n".join(f"- `{f['path']}`" for f in features) or "- none"
    return "\n\n".join([
        f"End-to-end scenarios and step definitions for {owner}/{repo}#{number}.",
        "## Features\n\n" + listing,
        f"Part of {owner}/{repo}#{number}",
        f"Companion PR: {companion}" if companion else "",
        "---\n" + footer,
    ]).replace("\n\n\n\n", "\n\n")
