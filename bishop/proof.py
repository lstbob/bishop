"""Check that every scenario of the spec has a test, without a model call or a running system."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from bishop import speclint
from bishop.globs import any_match

SKIP_DIRS = {".git", "bin", "obj", "node_modules"}
TEMPLATE_DIR = "templates"
_ATTRIBUTE = re.compile(r"[\[,]\s*(Given|When|Then|StepDefinition)(?:Attribute)?\b\s*")
_LITERAL = re.compile(r'\(\s*(?:@"((?:[^"]|"")*)"|"((?:[^"\\]|\\.)*)")')
_PATH = re.compile(r"[\w.\-]+(?:/[\w.\-]+)*\.(?:cs|ts|tsx|js|mjs|py|go|rs|java|kt|sh|feature)")
_TEST_NAME = re.compile(r"[A-Za-z_]\w*(?:(?:\.|::)[A-Za-z_]\w*)*")
_REGEX_HINT = re.compile(r"\(\?|\(\.|\[[^\]]+\][*+?]|\\[dwsDWS]|\.\*|\.\+|\|")
_PLACEHOLDER = re.compile(r"<[^<>]+>")
_PARAMETERS = {
    "string": r"""(?:"[^"]*"|'[^']*')""",
    "int": r"-?\d+", "long": r"-?\d+", "short": r"-?\d+", "byte": r"\d+",
    "float": r"-?\d*[.,]?\d+", "double": r"-?\d*[.,]?\d+", "decimal": r"-?\d*[.,]?\d+",
    "word": r"\S+",
}


def _files(root: Path):
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            yield Path(folder) / name


def _key(name: str) -> str:
    return " ".join(name.split()).casefold()


def map_problems(features: list[dict], scenario_map: list[dict], roots: list[Path], test_globs: list[str]) -> list[str]:
    """Scenarios that the map leaves out, and named tests that are not in the test files."""
    mapped: dict[str, list[str]] = {}
    for item in scenario_map:
        mapped.setdefault(_key(item.get("scenario", "")), []).extend(t.strip() for t in item.get("tests", []) if t.strip())
    problems: list[str] = []
    paths: list[str] = []
    words: set[str] = set()
    for root in roots:
        for path in _files(root):
            rel = path.relative_to(root).as_posix()
            paths.append("/" + rel)
            if any_match(rel, test_globs):
                words.update(re.findall(r"\w+", path.read_text(errors="replace")))
    for feature in features:
        for scenario in speclint.parse_gherkin(feature.get("content", "")).scenarios:
            tests = mapped.get(_key(scenario.name), [])
            if not tests:
                problems.append(f'scenario "{scenario.name}": no test in scenario_map')
            for test in tests:
                if _PATH.fullmatch(test):
                    found = any(p.endswith("/" + test) for p in paths)
                elif _TEST_NAME.fullmatch(test):
                    found = re.split(r"\.|::", test)[-1] in words
                else:
                    continue
                if not found:
                    problems.append(f'scenario "{scenario.name}": the test `{test}` does not exist')
    return problems


def _cucumber(expression: str) -> str:
    out = ""
    for token in re.findall(r"\\.|\{[^}]*\}|\([^)]*\)|\s+|[^\s\\{(]+|.", expression):
        if token.startswith("\\") and len(token) == 2:
            out += re.escape(token[1])
        elif token.startswith("{") and token.endswith("}"):
            out += _PARAMETERS.get(token[1:-1].lower(), ".*")
        elif token.startswith("(") and token.endswith(")") and len(token) > 2:
            out += f"(?:{re.escape(token[1:-1])})?"
        elif "/" in token.strip("/"):
            out += "(?:" + "|".join(re.escape(part) for part in token.split("/")) + ")"
        else:
            out += re.escape(token)
    return out


def _pattern(expression: str) -> re.Pattern:
    if expression.startswith("^") or expression.endswith("$") or _REGEX_HINT.search(expression):
        return re.compile(re.sub(r"\(\?<(?=[A-Za-z_])", "(?P<", expression))
    return re.compile(_cucumber(expression))


def reqnroll_bindings(root: Path) -> list[tuple[str, re.Pattern]] | None:
    """The step bindings below root. None when there are none, or when one cannot be read from the text."""
    found: list[tuple[str, re.Pattern]] = []
    for path in _files(root):
        if TEMPLATE_DIR in path.relative_to(root).parts[:-1]:
            continue
        if path.name in ("reqnroll.json", "specflow.json"):
            try:
                settings = json.loads(path.read_text(errors="replace"))
            except ValueError:
                return None
            if settings.get("stepAssemblies") or settings.get("bindingAssemblies"):
                return None
        if path.suffix != ".cs" or path.name.endswith(".feature.cs"):
            continue
        text = path.read_text(errors="replace")
        if "[Binding" not in text:
            continue
        for line in text.splitlines():
            if not line.lstrip().startswith("["):
                continue
            for attribute in _ATTRIBUTE.finditer(line):
                literal = _LITERAL.match(line, attribute.end())
                if not literal:
                    return None
                verbatim, plain = literal.groups()
                expression = verbatim.replace('""', '"') if verbatim is not None else re.sub(r"\\(.)", r"\1", plain)
                try:
                    found.append((attribute.group(1).lower(), _pattern(expression)))
                except re.error:
                    return None
    return found or None


def step_problems(feature_files: list[Path], e2e_project: Path) -> list[str]:
    """Steps of the e2e features that no Reqnroll binding matches. Other test tools are not checked."""
    bindings = reqnroll_bindings(e2e_project)
    if bindings is None:
        return []
    problems: list[str] = []
    for path in feature_files:
        if not path.is_file():
            continue
        feature = speclint.parse_gherkin(path.read_text())
        for scenario in feature.scenarios:
            if not {"api", "ui"} & set(speclint.scenario_level_tags(scenario)):
                continue
            for step in feature.background + scenario.steps:
                if scenario.outline and _PLACEHOLDER.search(step.text):
                    continue
                if not any(kind in (step.kind, "stepdefinition") and pattern.fullmatch(step.text)
                           for kind, pattern in bindings):
                    problems.append(
                        f'scenario "{scenario.name}": no step definition for "{step.kind.capitalize()} {step.text}"'
                    )
    return list(dict.fromkeys(problems))


def problems(ctx, scenario_map: list[dict]) -> list[str]:
    features = ctx.st.plan.get("features", [])
    if not features:
        return []
    found = map_problems(features, scenario_map, list(ctx.writable().values()), ctx.project.test_proof.test_globs)
    if ctx.e2e_configured:
        root = ctx.features_root()
        found += step_problems([root / f["path"] for f in features], root.parent)
    return found
