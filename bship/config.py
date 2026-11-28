"""Configuration loading."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path


DEFAULT_TIERS = {
    "simple": {"implement": "haiku", "fix": "haiku", "review": "sonnet"},
    "medium": {"implement": "sonnet", "fix": "sonnet", "review": "opus"},
    "complex": {"implement": "opus", "fix": "opus", "review": "opus"},
}
TIER_ROLES = {"implement", "fix", "review"}


def _default_tiers() -> dict[str, dict[str, str]]:
    return {tier: dict(roles) for tier, roles in DEFAULT_TIERS.items()}


@dataclass
class Models:
    plan: str = "sonnet"
    plan_escalate: str = "opus"
    tiers: dict[str, dict[str, str]] = field(default_factory=_default_tiers)


@dataclass
class Limits:
    max_verify_attempts: int = 3
    max_review_rounds: int = 3
    max_ci_rounds: int = 2
    stage_timeout_sec: int = 3600
    verify_timeout_sec: int = 1800
    ci_timeout_sec: int = 2400
    ci_poll_sec: int = 30
    ci_appear_grace_sec: int = 180
    max_budget_usd: float = 0.0


@dataclass
class AgentCfg:
    permission_mode: str = "auto"
    effort: str = "high"
    claude_bin: str = "claude"


@dataclass
class Board:
    number: int = 0
    owner: str = ""
    status_field: str = "Status"
    in_progress: str = "In progress"
    in_review: str = "In review"


@dataclass
class Gate:
    name: str
    run: list[str]
    repos: list[str] = field(default_factory=list)
    exclude_repos: list[str] = field(default_factory=list)
    only_if_glob: str = ""
    timeout_sec: int = 1800
    needs_repos: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class TestProof:
    mode: str = "require"
    gate: str = "unit"
    test_globs: list[str] = field(
        default_factory=lambda: ["tests/**", "**/*Tests.cs", "**/*.test.ts", "**/*.test.tsx", "**/*.spec.ts"]
    )
    code_globs: list[str] = field(
        default_factory=lambda: ["src/**", "app/**", "lib/**", "components/**"]
    )


@dataclass
class Project:
    name: str
    owner: str
    repos: list[str]
    context_repos: list[str] = field(default_factory=list)
    context_files: list[str] = field(default_factory=list)
    default_branch: str = "main"
    skip_title_prefixes: list[str] = field(default_factory=lambda: ["[Epic]"])
    forbidden_added_patterns: list[str] = field(default_factory=lambda: ["TODO", "FIXME"])
    board: Board = field(default_factory=Board)
    gates: list[Gate] = field(default_factory=list)
    test_proof: TestProof = field(default_factory=TestProof)
    project_dir: Path = field(default_factory=Path)


@dataclass
class Config:
    workdir: Path
    max_parallel: int
    trigger_label: str
    auto_merge: bool
    fix_severities: list[str]
    commit_trailer: str
    pr_footer: str
    models: Models
    limits: Limits
    agent: AgentCfg
    projects: list[Project]
    source: Path

    def project_for(self, owner: str, repo: str) -> Project:
        for project in self.projects:
            if project.owner == owner and repo in project.repos:
                return project
        raise KeyError(f"no project lists {owner}/{repo}")

    def model_for(self, complexity: str, role: str) -> str:
        tier = complexity if complexity in self.models.tiers else "medium"
        return self.models.tiers[tier][role]

    def gates_for(self, project: Project, repo: str) -> list[Gate]:
        return [
            g for g in project.gates
            if (not g.repos or repo in g.repos) and repo not in g.exclude_repos
        ]


DEFAULT_TRAILER = "Co-Authored-By: Claude <noreply@anthropic.com>"
DEFAULT_FOOTER = "🤖 Generated with [Claude Code](https://claude.com/claude-code) · shipped by bship"
FACTORY_KEYS = {
    "workdir", "max_parallel", "trigger_label", "auto_merge",
    "fix_severities", "commit_trailer", "pr_footer",
}
PROJECT_KEYS = {
    "name", "owner", "repos", "context_repos", "context_files", "default_branch",
    "skip_title_prefixes", "forbidden_added_patterns", "gate", "test_proof", "board",
}


def _check_keys(table: str, data: dict, allowed: set[str]) -> None:
    for key in data:
        if key not in allowed:
            raise ValueError(f"unknown config key {table}.{key}")


def _fill(table: str, cls, data: dict):
    _check_keys(table, data, {f.name for f in fields(cls)})
    return cls(**data)


def _parse_models(data: dict) -> Models:
    tiers_in = data.pop("tiers", {})
    models = _fill("models", Models, data)
    _check_keys("models.tiers", tiers_in, set(DEFAULT_TIERS))
    for tier, roles in tiers_in.items():
        _check_keys(f"models.tiers.{tier}", roles, TIER_ROLES)
        models.tiers[tier].update(roles)
    return models


def _resolve_path(raw: str, base: Path) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = base / path
    return path


def _parse_project(data: dict, base: Path) -> Project:
    _check_keys("project", data, PROJECT_KEYS)
    gates = [_fill("project.gate", Gate, dict(g)) for g in data.get("gate", [])]
    test_proof = _fill("project.test_proof", TestProof, dict(data.get("test_proof", {})))
    board = _fill("project.board", Board, dict(data.get("board", {})))
    kwargs = {
        key: data[key]
        for key in (
            "name", "owner", "repos", "context_repos", "default_branch",
            "skip_title_prefixes", "forbidden_added_patterns",
        )
        if key in data
    }
    files = [str(_resolve_path(p, base)) for p in data.get("context_files", [])]
    return Project(
        **kwargs,
        context_files=files,
        board=board,
        gates=gates,
        test_proof=test_proof,
        project_dir=base,
    )


def _read(path: Path) -> dict:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _find_config() -> Path:
    env = os.environ.get("BSHIP_CONFIG")
    candidates = [Path(env)] if env else []
    candidates += [Path.cwd() / "bship.toml", Path.home() / ".config" / "bship" / "config.toml"]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "no bship config: pass --config, set BSHIP_CONFIG, or create ~/.config/bship/config.toml"
    )


def load_config(path: Path | None) -> Config:
    path = (path or _find_config()).expanduser().resolve()
    data = _read(path)
    _check_keys("top-level", data, {"include", "factory", "models", "limits", "agent", "project"})

    factory = dict(data.get("factory", {}))
    _check_keys("factory", factory, FACTORY_KEYS)
    models = _parse_models(dict(data.get("models", {})))
    limits = _fill("limits", Limits, dict(data.get("limits", {})))
    agent = _fill("agent", AgentCfg, dict(data.get("agent", {})))

    projects = [_parse_project(p, path.parent) for p in data.get("project", [])]
    for rel in data.get("include", []):
        inc = _resolve_path(rel, path.parent)
        inc_data = _read(inc)
        _check_keys("include", inc_data, {"project"})
        projects += [_parse_project(p, inc.parent) for p in inc_data.get("project", [])]
    if not projects:
        raise ValueError("config defines no [[project]]")

    return Config(
        workdir=Path(factory.get("workdir", "~/.bship")).expanduser().resolve(),
        max_parallel=int(factory.get("max_parallel", 2)),
        trigger_label=factory.get("trigger_label", "bship"),
        auto_merge=bool(factory.get("auto_merge", False)),
        fix_severities=list(factory.get("fix_severities", ["blocker", "major", "minor"])),
        commit_trailer=factory.get("commit_trailer", DEFAULT_TRAILER),
        pr_footer=factory.get("pr_footer", DEFAULT_FOOTER),
        models=models,
        limits=limits,
        agent=agent,
        projects=projects,
        source=path,
    )
