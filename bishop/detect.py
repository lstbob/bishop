"""Stack detection and preset gates."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from bishop.config import Gate

SLN = (
    "sln=$(ls *.sln *.slnx */*.sln */*.slnx 2>/dev/null | head -1); "
    '[ -n "$sln" ] || { echo "bishop: no .sln or .slnx file at the repo root or one level down" >&2; exit 2; }; '
)
DOTNET_AUDIT_PY = (
    "import json,sys\n"
    "d=json.load(sys.stdin)\n"
    "s=[v.get('severity','') for p in d.get('projects',[]) for f in p.get('frameworks',[])"
    " for k in ('topLevelPackages','transitivePackages') for x in f.get(k,[]) for v in x.get('vulnerabilities',[])]\n"
    "bad=[x for x in s if x in ('High','Critical')]\n"
    "print(f'bishop: {len(s)} vulnerable packages, {len(bad)} High or Critical', file=sys.stderr)\n"
    "sys.exit(1 if bad else 0)\n"
)
DOTNET_AUDIT = (
    'out=$(dotnet list "$sln" package --vulnerable --include-transitive --format json) || '
    '{ code=$?; echo "bishop: dotnet list package failed with exit code $code" >&2; exit "$code"; }; '
    "printf '%s' \"$out\" | python3 -c \"$BISHOP_AUDIT_PY\""
)
NODE_AUDIT = {
    "npm": "npm audit --audit-level=high",
    "pnpm": "pnpm audit --audit-level high",
    "yarn": "yarn npm audit --severity high",
}
COMMON_TEST_GLOBS = ["test/**", "tests/**"]
TEST_GLOBS = {
    "dotnet": ["**/*Tests.cs"],
    "node": [
        "**/*.test.[jt]s*", "**/*.test.[cm][jt]s", "**/*.spec.[jt]s*", "**/*.spec.[cm][jt]s", "**/__tests__/**",
    ],
    "python": ["**/test_*.py", "**/*_test.py", "**/conftest.py"],
    "go": ["**/*_test.go", "**/testdata/**"],
    "rust": ["**/tests/**"],
    "maven": ["**/src/test/**"],
    "gradle": ["**/src/test/**"],
}
NPM_DEFAULT_TEST = 'echo "Error: no test specified" && exit 1'


def _has(root: Path, *patterns: str) -> bool:
    return any(next(root.glob(p), None) is not None for p in patterns)


def detect(root: Path) -> list[str]:
    stacks = []
    if _has(root, "*.sln", "*.slnx", "*.csproj", "*/*.sln", "*/*.slnx"):
        stacks.append("dotnet")
    if (root / "package.json").is_file():
        stacks.append("node")
    if _has(root, "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt"):
        stacks.append("python")
    if (root / "go.mod").is_file():
        stacks.append("go")
    if (root / "Cargo.toml").is_file():
        stacks.append("rust")
    if (root / "pom.xml").is_file():
        stacks.append("maven")
    if _has(root, "build.gradle", "build.gradle.kts"):
        stacks.append("gradle")
    return stacks


def test_globs(stacks: list[str]) -> list[str]:
    found = COMMON_TEST_GLOBS + [glob for stack in stacks for glob in TEST_GLOBS[stack]]
    return list(dict.fromkeys(found))


def node_pm(root: Path) -> str:
    if (root / "pnpm-lock.yaml").is_file():
        return "pnpm"
    if (root / "yarn.lock").is_file():
        return "yarn"
    if (root / "bun.lockb").is_file():
        return "bun"
    return "npm"


def _package(root: Path) -> dict:
    try:
        return json.loads((root / "package.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _read(root: Path, name: str) -> str:
    try:
        return (root / name).read_text()
    except OSError:
        return ""


def _dotnet() -> list[tuple[str, str, dict]]:
    unit = 'dotnet test "$sln" --nologo -v q --filter "FullyQualifiedName!~Integration&FullyQualifiedName!~E2E"'
    integ = 'dotnet test "$sln" --nologo -v q --filter "FullyQualifiedName~Integration"'
    return [
        ("format", SLN + 'dotnet format "$sln" --verbosity quiet', {"kind": "format"}),
        ("build", SLN + 'dotnet build "$sln" --nologo -v q', {}),
        ("unit", SLN + unit, {}),
        ("integration", SLN + integ, {"only_if_glob": "**/*Integration*.csproj"}),
        ("deps", SLN + DOTNET_AUDIT, {"when": "deps", "env": {"BISHOP_AUDIT_PY": DOTNET_AUDIT_PY}}),
    ]


def _node(root: Path) -> list[tuple[str, str, dict]]:
    pm = node_pm(root)
    pkg = _package(root)
    scripts = pkg.get("scripts", {})
    deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    out = [("install", "npm ci --no-audit --no-fund" if pm == "npm" else f"{pm} install --frozen-lockfile", {})]
    if "prettier" in deps:
        out.append(("format", f"{pm} exec prettier --write .", {"kind": "format"}))
    if "lint" in scripts:
        out.append(("lint", f"{pm} run lint", {}))
    if "build" in scripts:
        out.append(("build", f"{pm} run build", {}))
    if "test" in scripts and scripts["test"].strip() not in (NPM_DEFAULT_TEST, NPM_DEFAULT_TEST.split(" && ")[0]):
        out.append(("unit", f"{pm} test", {}))
    if pm in NODE_AUDIT:
        out.append(("deps", NODE_AUDIT[pm], {"when": "deps"}))
    return out


def _python(root: Path) -> list[tuple[str, str, dict]]:
    pyproject = _read(root, "pyproject.toml")
    out = []
    if "ruff" in pyproject:
        out += [("format", "ruff format .", {"kind": "format"}), ("lint", "ruff check .", {})]
    if (root / "tests").is_dir() or "pytest" in pyproject:
        out.append(("unit", "python -m pytest -q", {}))
    else:
        out.append(("unit", "python -m unittest discover -q", {}))
    if shutil.which("pip-audit"):
        out.append(("deps", "pip-audit", {"when": "deps"}))
    return out


def _gradle(root: Path) -> list[tuple[str, str, dict]]:
    cmd = "./gradlew build" if (root / "gradlew").is_file() else "gradle build"
    return [("build", cmd, {})]


def preset_gates(root: Path) -> list[Gate]:
    builders = {
        "dotnet": lambda: _dotnet(),
        "node": lambda: _node(root),
        "python": lambda: _python(root),
        "go": lambda: [
            ("format", "gofmt -w .", {"kind": "format"}),
            ("build", "go build ./...", {}),
            ("unit", "go test ./...", {}),
        ],
        "rust": lambda: [
            ("format", "cargo fmt", {"kind": "format"}),
            ("build", "cargo build --quiet", {}),
            ("unit", "cargo test --quiet", {}),
        ],
        "maven": lambda: [("build", "mvn -q -B verify", {})],
        "gradle": lambda: _gradle(root),
    }
    stacks = detect(root)
    gates = []
    for stack in stacks:
        for name, cmd, extra in builders[stack]():
            label = f"{stack}:{name}" if len(stacks) > 1 else name
            gates.append(Gate(name=label, run=[cmd], **extra))
    return gates
