"""Lint for EARS requirements and Gherkin features; traceability table."""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from dataclasses import dataclass, field

_FLAGS = re.IGNORECASE | re.DOTALL
_END = r"\.?$"

EARS_PATTERNS = {
    "ubiquitous": re.compile(r"^The [^,]+? shall .+?" + _END, _FLAGS),
    "event": re.compile(r"^When .+?, the [^,]+? shall .+?" + _END, _FLAGS),
    "state": re.compile(r"^While .+?, the [^,]+? shall .+?" + _END, _FLAGS),
    "unwanted": re.compile(r"^If .+?, then the [^,]+? shall .+?" + _END, _FLAGS),
    "optional": re.compile(r"^Where .+?, the [^,]+? shall .+?" + _END, _FLAGS),
}
_COMPLEX = re.compile(
    r"^(Where .+?, )?(While .+?, )?((?:When|If) .+?, (?:then )?)?the [^,]+? shall .+?" + _END, _FLAGS
)
_VAGUE = re.compile(
    r"(?i)\b(appropriate|user-friendly|fast|easy|etc\.?|and/or|as needed|if possible|quickly)(?=\W|$)"
)
LEVELS = ("unit", "api", "ui")
STRATEGIES = ("behaviour_change", "refactor", "docs_or_config")


def match_pattern(text: str) -> str | None:
    text = text.strip()
    match = _COMPLEX.match(text)
    if match and sum(g is not None for g in match.groups()) >= 2:
        return "complex"
    for name in ("unwanted", "event", "state", "optional", "ubiquitous"):
        if EARS_PATTERNS[name].match(text):
            return name
    return None


def lint_requirements(reqs: list[dict]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for req in reqs:
        rid, text = req.get("id", ""), req.get("text", "")
        if rid in seen:
            errors.append(f"{rid}: duplicate id")
        seen.add(rid)
        if not re.fullmatch(r"REQ-\d+", rid):
            errors.append(f"{rid}: id must match REQ-<number>")
        matched = match_pattern(text)
        if matched is None:
            errors.append(f'{rid}: not EARS: "{text}"')
        elif req.get("pattern") and req["pattern"] != matched:
            errors.append(f"{rid}: declared pattern {req['pattern']} but the text is {matched}")
        lowered = text.lower()
        if lowered.count(" shall ") > 1:
            errors.append(f'{rid}: one requirement per "shall"')
        response = text.split(" shall ", 1)[1] if " shall " in text else ""
        vague = _VAGUE.search(response)
        if vague:
            errors.append(f'{rid}: vague word "{vague.group(1)}"')
    return errors


@dataclass
class Step:
    kind: str
    text: str
    extra: list[str] = field(default_factory=list)


@dataclass
class Scenario:
    name: str
    tags: list[str]
    steps: list[Step] = field(default_factory=list)
    outline: bool = False
    has_examples: bool = False


@dataclass
class Feature:
    title: str | None = None
    tags: list[str] = field(default_factory=list)
    background: list[Step] = field(default_factory=list)
    scenarios: list[Scenario] = field(default_factory=list)


_STEP = re.compile(r"^(Given|When|Then|And|But|\*)\s+(.*)$")


def parse_gherkin(text: str) -> Feature:
    feature = Feature()
    pending: list[str] = []
    section = "feature"
    current: Scenario | None = None
    last_step: Step | None = None
    last_kind = "given"
    in_doc = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith('"""') or line.startswith("```"):
            in_doc = not in_doc
            if last_step is not None:
                last_step.extra.append(line)
            continue
        if in_doc:
            if last_step is not None:
                last_step.extra.append(line)
            continue
        if not line or line.startswith("#"):
            continue
        if line.startswith("@"):
            pending += line.split()
            continue
        if line.startswith("|"):
            if last_step is not None:
                last_step.extra.append(line)
            continue
        if line.startswith("Feature:"):
            feature.title = line[len("Feature:"):].strip()
            feature.tags = pending
            pending = []
            section = "feature"
        elif line.startswith("Background:"):
            section, current, last_step, last_kind = "background", None, None, "given"
            pending = []
        elif re.match(r"^Scenario( Outline| Template)?:", line):
            outline = not line.startswith("Scenario:")
            name = line.split(":", 1)[1].strip()
            current = Scenario(name, list(dict.fromkeys(feature.tags + pending)), outline=outline)
            feature.scenarios.append(current)
            pending = []
            section, last_step, last_kind = "scenario", None, "given"
        elif line.startswith("Examples:") or line.startswith("Scenarios:"):
            if current is not None:
                current.has_examples = True
            pending = []
            last_step = None
        else:
            match = _STEP.match(line)
            if not match:
                continue
            word, body = match.groups()
            kind = word.lower() if word in ("Given", "When", "Then") else last_kind
            last_kind = kind
            step = Step(kind, body.strip())
            last_step = step
            if section == "background":
                feature.background.append(step)
            elif current is not None:
                current.steps.append(step)
    return feature


def scenario_level_tags(scenario: Scenario) -> list[str]:
    return [t[1:] for t in scenario.tags if t[1:] in LEVELS]


def scenario_req_tags(scenario: Scenario) -> list[str]:
    return [t[1:] for t in scenario.tags if re.fullmatch(r"@REQ-\d+", t)]


def _parsed(features: list[dict]) -> list[tuple[str, Feature]]:
    return [(f.get("path", ""), parse_gherkin(f.get("content", ""))) for f in features]


def lint_features(
    features: list[dict], reqs: list[dict], ui_impact: str, api_impact: bool, test_strategy: str
) -> list[str]:
    errors: list[str] = []
    if test_strategy == "docs_or_config":
        return ["docs_or_config needs no scenarios"] if features else []
    known = {r.get("id") for r in reqs}
    covered: set[str] = set()
    levels: set[str] = set()
    for path, feature in _parsed(features):
        parts = PurePosixPath(path).parts
        if (not path.endswith(".feature") or path.startswith("/") or "\\" in path
                or re.match(r"^[A-Za-z]:", path) or ".." in parts):
            errors.append(f"{path}: path must be relative, end in .feature and have no .. part")
        if feature.title is None:
            errors.append(f"{path}: missing Feature:")
        if not feature.scenarios:
            errors.append(f"{path}: feature has no scenario")
        names: set[str] = set()
        for sc in feature.scenarios:
            label = f'{path}: scenario "{sc.name}"'
            if sc.name in names:
                errors.append(f"{label}: duplicate scenario name")
            names.add(sc.name)
            kinds = [s.kind for s in sc.steps]
            if "when" not in kinds:
                errors.append(f"{label}: no When step")
            if "then" not in kinds:
                errors.append(f"{label}: no Then step")
            if "when" in kinds and "then" in kinds and kinds.index("then") < kinds.index("when"):
                errors.append(f"{label}: Then before the first When")
            tags = scenario_req_tags(sc)
            if not tags:
                errors.append(f"{label}: no @REQ-n tag")
            for tag in tags:
                if tag not in known:
                    errors.append(f"{label}: tag @{tag} is not a requirement")
                covered.add(tag)
            lv = scenario_level_tags(sc)
            if len(lv) != 1:
                errors.append(f"{label}: needs exactly one of @unit, @api, @ui")
            levels.update(lv)
    if test_strategy == "behaviour_change":
        for req in reqs:
            if req.get("id") not in covered:
                errors.append(f"{req.get('id')} has no scenario")
        if ui_impact != "none" and "ui" not in levels:
            errors.append(f"ui_impact is {ui_impact} but no @ui scenario exists")
        if api_impact and "api" not in levels:
            errors.append("api_impact is true but no @api scenario exists")
    return errors


def lint_spec(spec: dict) -> list[str]:
    strategy = spec.get("test_strategy", "behaviour_change")
    reqs = spec.get("requirements", [])
    errors: list[str] = []
    if strategy in ("behaviour_change", "refactor") and not reqs:
        errors.append("the spec has no requirements")
    errors += lint_requirements(reqs)
    errors += lint_features(
        spec.get("features", []), reqs, spec.get("ui_impact", "none"),
        bool(spec.get("api_impact", False)), strategy,
    )
    return errors


def lint_strategy(
    spec: dict, issue_title: str, issue_labels: list[str], docs_globs: list[str],
    bug_labels: list[str], bug_title_prefixes: list[str],
) -> list[str]:
    from bishop.globs import glob_match

    strategy = spec.get("test_strategy", "behaviour_change")
    errors: list[str] = []
    is_bug = any(issue_title.startswith(p) for p in bug_title_prefixes) or any(
        label.lower() in {b.lower() for b in bug_labels} for label in issue_labels
    )
    if is_bug and strategy != "behaviour_change":
        errors.append(
            f"the issue is a bug, so test_strategy must be behaviour_change, not {strategy}; "
            "write a scenario that fails before the fix"
        )
    if strategy == "docs_or_config":
        code = [f for f in spec.get("files", []) if not any(glob_match(f, g) for g in docs_globs)]
        if code:
            errors.append(
                "test_strategy docs_or_config is only for documentation files; these planned files are code: "
                + ", ".join(code[:5])
            )
    return errors


def levels_present(features: list[dict]) -> set[str]:
    found: set[str] = set()
    for _, feature in _parsed(features):
        for sc in feature.scenarios:
            found.update(scenario_level_tags(sc))
    return found


def traceability(reqs: list[dict], features: list[dict]) -> list[dict]:
    rows = []
    parsed = _parsed(features)
    for req in reqs:
        names: list[str] = []
        levels: list[str] = []
        for _, feature in parsed:
            for sc in feature.scenarios:
                if req.get("id") in scenario_req_tags(sc):
                    names.append(sc.name)
                    levels += [lv for lv in scenario_level_tags(sc) if lv not in levels]
        rows.append({"req": req.get("id", ""), "scenarios": names, "levels": levels})
    return rows


def render_traceability(rows: list[dict], results: dict[str, str] | None = None) -> str:
    lines = ["| Requirement | Scenarios | Level | Result |", "|---|---|---|---|"]
    for row in rows:
        if results is None:
            result = "-"
        else:
            result = ", ".join(f"{lv}: {results.get(lv, '-')}" for lv in row["levels"]) or "-"
        scenarios = "; ".join(n.replace("|", "\\|") for n in row["scenarios"]) or "-"
        lines.append(f"| {row['req']} | {scenarios} | {', '.join(row['levels']) or '-'} | {result} |")
    return "\n".join(lines)


def render_requirements(reqs: list[dict]) -> str:
    if not reqs:
        return "- none"
    return "\n".join(f"- {r['id']} ({r.get('pattern', '')}): {r['text']}" for r in reqs)


def render_features(features: list[dict]) -> str:
    if not features:
        return "none"
    return "\n\n".join(f"`{f['path']}`\n\n```gherkin\n{f['content'].strip()}\n```" for f in features)
