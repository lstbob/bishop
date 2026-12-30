"""Configuration loading."""
from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, field, fields
from pathlib import Path


DEFAULT_TIERS = {
    "simple": {"implement": "haiku", "fix": "haiku", "review": "sonnet", "tests": "haiku", "security": "sonnet"},
    "medium": {"implement": "sonnet", "fix": "sonnet", "review": "opus", "tests": "sonnet", "security": "opus"},
    "complex": {"implement": "sonnet", "fix": "sonnet", "review": "opus", "tests": "sonnet", "security": "opus"},
}
DEFAULT_EFFORTS = {
    "rate": "low", "spec": "high", "review": "high", "security": "high",
    "tests": "medium", "implement": "medium", "fix": "medium",
}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
TIER_ROLES = {"implement", "fix", "review", "tests", "security"}
NOTIFY_EVENTS = {"failed", "circuit_open", "daily_budget", "done", "waiting_limit",
                 "usage_warning", "usage_pause", "improve_pr", "improve_merged", "review_needed"}


def _default_tiers() -> dict[str, dict[str, str]]:
    return {tier: dict(roles) for tier, roles in DEFAULT_TIERS.items()}


@dataclass
class Models:
    plan: str = "sonnet"
    plan_escalate: str = "opus"
    rate: str = "haiku"
    rereview: str = "sonnet"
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
    max_budget_usd: float = 8.0
    max_spec_fixes: int = 2
    max_node_visits: int = 12
    max_converge_iterations: int = 6
    max_cost_usd_per_issue: float = 25.0
    max_run_minutes: int = 180
    limit_fallback_wait_minutes: int = 60
    max_security_rounds: int = 2
    max_sync_rounds: int = 3
    usage_pause_at: float = 0.70
    usage_warn_at: float = 0.60
    usage_probe_minutes: int = 10
    usage_idle_probe_minutes: int = 30
    e2e_up_retries: int = 1
    max_ci_reruns: int = 1


@dataclass
class Notify:
    on: list[str] = field(
        default_factory=lambda: [
            "failed", "circuit_open", "daily_budget", "usage_warning", "usage_pause",
            "review_needed",
        ]
    )
    github_repo: str = ""
    workflow: str = "notify.yml"
    assignee: str = ""
    command: str = ""
    detail: str = "minimal"


@dataclass
class Improve:
    enabled: bool = False
    harness_repo: str = ""
    min_count: int = 3
    min_refs: int = 2
    window_days: int = 7
    max_attempts: int = 2
    model: str = "opus"
    fix_model: str = "sonnet"
    max_diff_lines: int = 400
    verify: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class AgentCfg:
    permission_mode: str = "auto"
    effort: str = "high"
    claude_bin: str = "claude"
    reuse_session: bool = False
    efforts: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_EFFORTS))
    keep_env: list[str] = field(default_factory=list)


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
    kind: str = "check"
    when: str = "always"
    retries: int = 0
    cwd: str = ""


@dataclass
class Proposal:
    title: str
    body: str
    done_glob: str
    search: str = ""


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
class SpecCfg:
    dir: str = "specs"
    commit: bool = True
    approve: bool = False
    docs_globs: list[str] = field(default_factory=lambda: ["**/*.md", "docs/**", "**/*.txt", "LICENSE*"])
    bug_labels: list[str] = field(default_factory=lambda: ["bug", "regression"])
    bug_title_prefixes: list[str] = field(default_factory=lambda: ["[Bug]", "[Hotfix]"])


@dataclass
class E2ECfg:
    repo: str = ""
    features_dir: str = "e2e/features"
    feature_tag: str = ""
    hint: str = "Gherkin features; step definitions are next to them."
    needs_repos: list[str] = field(default_factory=list)
    up: list[str] = field(default_factory=list)
    down: list[str] = field(default_factory=list)
    api: list[str] = field(default_factory=list)
    ui: list[str] = field(default_factory=list)
    timeout_sec: int = 2400
    infra_patterns: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    env_prefixes: list[str] = field(default_factory=lambda: ["BISHOP_", "E2E_"])
    logs: list[str] = field(default_factory=list)
    enabled: bool = True
    repos: dict[str, dict] = field(default_factory=dict)


@dataclass
class GraphCfg:
    skip: list[str] = field(default_factory=list)
    extra: list[dict] = field(default_factory=list)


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
    skip_labels: list[str] = field(
        default_factory=lambda: ["wontfix", "duplicate", "question", "blocked", "on-hold"]
    )
    max_story_points: int = 0
    max_diff_lines: int = 1500
    max_file_mb: float = 5.0
    gates_mode: str = "explicit"
    preset_extend: bool = False
    branching: str = "gitflow"
    develop_branch: str = "develop"
    test_support_globs: list[str] = field(default_factory=lambda: [
        "*.sln", "*.slnx", "**/*Tests.csproj", "**/*.Tests.csproj", "**/*IntegrationTests.csproj",
        "**/*E2E.csproj", "package.json", "package-lock.json",
    ])
    review_paths: list[str] = field(default_factory=list)
    spec: SpecCfg = field(default_factory=SpecCfg)
    e2e: E2ECfg = field(default_factory=E2ECfg)
    graph: GraphCfg = field(default_factory=GraphCfg)
    no_checks_repos: list[str] = field(default_factory=list)
    prepare: list[str] = field(default_factory=list)
    review_defaults: bool = True
    version_files: list[str] = field(default_factory=list)
    proposals: list[Proposal] = field(default_factory=list)


@dataclass
class Config:
    workdir: Path
    max_parallel: int
    trigger_label: str
    auto_merge: bool
    auto_release: bool
    fix_severities: list[str]
    commit_trailer: str
    pr_footer: str
    models: Models
    limits: Limits
    agent: AgentCfg
    projects: list[Project]
    source: Path
    notify: Notify = field(default_factory=Notify)
    max_cost_usd_per_day: float = 150.0
    max_consecutive_failures: int = 3
    improve: Improve = field(default_factory=Improve)
    executor: str = "any"
    publish_state: bool = False
    trusted_authors: list[str] = field(default_factory=list)
    trusted_labelers: list[str] = field(default_factory=list)

    def project_for(self, owner: str, repo: str) -> Project:
        for project in self.projects:
            if project.owner == owner and repo in project.repos:
                return project
        raise KeyError(f"no project lists {owner}/{repo}")

    def effort_for(self, role: str) -> str:
        return self.agent.efforts.get(role, self.agent.effort)

    def model_for(self, complexity: str, role: str) -> str:
        tier = complexity if complexity in self.models.tiers else "medium"
        return self.models.tiers[tier][role]

    def gates_for(
        self, project: Project, repo: str, root: Path | None = None, preset: list[Gate] | None = None
    ) -> list[Gate]:
        explicit = [
            g for g in project.gates
            if (not g.repos or repo in g.repos) and repo not in g.exclude_repos
        ]
        if project.gates_mode == "auto":
            if preset is not None:
                base = preset
            else:
                if root is None:
                    raise ValueError("gates = \"auto\" needs the repository root")
                from bishop import detect
                base = detect.preset_gates(root)
        elif project.preset_extend and (root is not None or preset is not None):
            if preset is None:
                from bishop import detect
                preset = detect.preset_gates(root)
            base = preset + explicit
        else:
            base = explicit
        return base + e2e_gates(e2e_for(project, repo, root))

    def e2e_for(self, project: Project, repo: str, root: Path | None = None) -> E2ECfg:
        return e2e_for(project, repo, root)


def solution_name(root: Path | None) -> str:
    if root is None or not root.is_dir():
        return ""
    return solution_stem(p.name for p in root.iterdir())


def solution_stem(names: Iterable[str]) -> str:
    found = sorted(n for n in names if n.endswith((".sln", ".slnx")))
    if not found:
        return ""
    stem = Path(found[0]).stem
    return stem.split(".", 1)[1] if "." in stem else stem


def expand(text: str, repo: str, sln: str, have_root: bool = True) -> str:
    text = text.replace("{repo}", repo)
    return text.replace("{sln_name}", sln) if have_root else text


def e2e_for(project: Project, repo: str, root: Path | None = None) -> E2ECfg:
    base = project.e2e
    merged = {f.name: getattr(base, f.name) for f in fields(E2ECfg) if f.name != "repos"}
    for key, value in base.repos.get(repo, {}).items():
        if key == "env":
            merged["env"] = {**merged["env"], **value}
        else:
            merged[key] = list(value) if isinstance(value, list) else value
    sln = solution_name(root)
    have_root = root is not None
    for key in ("features_dir", "hint"):
        merged[key] = expand(merged[key], repo, sln, have_root)
    for key in ("up", "down", "logs", "api", "ui"):
        merged[key] = [expand(c, repo, sln, have_root) for c in merged[key]]
    return E2ECfg(**merged)


def e2e_gates(e2e: E2ECfg) -> list[Gate]:
    gates = []
    if not e2e.enabled:
        return gates
    for name, when, cmds in (("e2e-api", "api", e2e.api), ("e2e-ui", "ui", e2e.ui)):
        if cmds:
            gates.append(Gate(
                name=name, run=list(cmds), when=when, cwd="e2e", timeout_sec=e2e.timeout_sec,
                needs_repos=list(e2e.needs_repos), env=dict(e2e.env),
            ))
    return gates


DEFAULT_TRAILER = "Co-Authored-By: Claude <noreply@anthropic.com>"
DEFAULT_FOOTER = "🤖 Generated with [Claude Code](https://claude.com/claude-code) · shipped by bishop"
FACTORY_KEYS = {
    "workdir", "max_parallel", "trigger_label", "auto_merge", "auto_release",
    "fix_severities", "commit_trailer", "pr_footer", "max_cost_usd_per_day",
    "max_consecutive_failures", "executor", "trusted_authors", "trusted_labelers", "publish_state",
}
EXECUTORS = ("any", "local", "cloud")
PROJECT_KEYS = {
    "name", "owner", "repos", "context_repos", "context_files", "default_branch",
    "skip_title_prefixes", "forbidden_added_patterns", "gate", "gates", "proposal", "test_proof", "board",
    "skip_labels", "max_story_points", "max_diff_lines", "max_file_mb", "preset_extend", "spec", "e2e", "graph",
    "branching", "develop_branch", "test_support_globs", "review_paths", "no_checks_repos", "prepare",
    "review_defaults", "version_files",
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


def _parse_agent(data: dict) -> AgentCfg:
    efforts_in = data.pop("efforts", {})
    agent = _fill("agent", AgentCfg, data)
    for role, effort in efforts_in.items():
        if effort not in EFFORTS:
            raise ValueError(f"agent.efforts: {role} must be one of {', '.join(EFFORTS)}")
        agent.efforts[role] = effort
    return agent


def _resolve_path(raw: str, base: Path) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = base / path
    return path


def split_context_file(entry: str) -> tuple[str, str]:
    """Split "repo:path" into its parts. The repo is empty for a file on this computer."""
    match = re.fullmatch(r"([\w.-]+):(.+)", entry)
    return (match.group(1), match.group(2)) if match else ("", entry)


def _context_file(raw: str, context_repos: list[str], base: Path) -> str:
    repo, path = split_context_file(raw)
    if not repo:
        return str(_resolve_path(raw, base))
    if repo not in context_repos:
        raise ValueError(f"project.context_files: {raw!r} names a repo that is not in context_repos")
    if path.startswith("/") or ".." in Path(path).parts:
        raise ValueError(f"project.context_files: {raw!r} must be a path inside the repo")
    return raw


def _parse_gate(data: dict) -> Gate:
    gate = _fill("project.gate", Gate, dict(data))
    if gate.kind not in ("check", "format"):
        raise ValueError(f"unknown config value project.gate.kind = {gate.kind!r}")
    if gate.when not in ("always", "api", "ui", "code", "deps"):
        raise ValueError(f"unknown config value project.gate.when = {gate.when!r}")
    return gate


def _parse_proposal(data: dict) -> Proposal:
    missing = [key for key in ("title", "body", "done_glob") if not data.get(key)]
    if missing:
        raise ValueError(f"project.proposal: {', '.join(missing)} must be set")
    proposal = _fill("project.proposal", Proposal, dict(data))
    proposal.search = proposal.search or proposal.title
    return proposal


def _check_patterns(patterns: list[str]) -> None:
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error:
            raise ValueError(f"e2e.infra_patterns: invalid pattern {pattern}") from None


def _check_prefixes(prefixes: list[str]) -> None:
    for prefix in prefixes:
        if not isinstance(prefix, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]*_", prefix):
            raise ValueError(f"e2e.env_prefixes: invalid prefix {prefix!r}")


def _parse_e2e(data: dict) -> E2ECfg:
    repos = dict(data.get("repos", {}))
    allowed = {f.name for f in fields(E2ECfg)} - {"repos"}
    for name, override in repos.items():
        _check_keys(f"project.e2e.repos.{name}", override, allowed)
        _check_patterns(override.get("infra_patterns", []))
        _check_prefixes(override.get("env_prefixes", []))
    _check_patterns(data.get("infra_patterns", []))
    _check_prefixes(data.get("env_prefixes", []))
    return _fill("project.e2e", E2ECfg, {**data, "repos": repos})


def _parse_project(data: dict, base: Path) -> Project:
    _check_keys("project", data, PROJECT_KEYS)
    gates = [_parse_gate(g) for g in data.get("gate", [])]
    mode = data.get("gates", "explicit")
    if mode not in ("auto", "explicit"):
        raise ValueError(f"unknown config value project.gates = {mode!r}")
    branching = data.get("branching", "gitflow")
    if branching not in ("gitflow", "trunk"):
        raise ValueError(f"unknown config value project.branching = {branching!r}")
    graph = _fill("project.graph", GraphCfg, dict(data.get("graph", {})))
    from bishop import graph as graph_mod
    graph_mod.check_overrides(graph)
    test_proof = _fill("project.test_proof", TestProof, dict(data.get("test_proof", {})))
    board = _fill("project.board", Board, dict(data.get("board", {})))
    kwargs = {
        key: data[key]
        for key in (
            "name", "owner", "repos", "context_repos", "default_branch",
            "skip_title_prefixes", "forbidden_added_patterns", "skip_labels",
            "max_story_points", "max_diff_lines", "max_file_mb", "preset_extend", "branching", "develop_branch",
            "test_support_globs", "review_paths", "no_checks_repos", "prepare", "review_defaults", "version_files",
        )
        if key in data
    }
    files = [_context_file(p, data.get("context_repos", []), base) for p in data.get("context_files", [])]
    return Project(
        **kwargs,
        context_files=files,
        board=board,
        gates=gates,
        gates_mode=mode,
        spec=_fill("project.spec", SpecCfg, dict(data.get("spec", {}))),
        e2e=_parse_e2e(dict(data.get("e2e", {}))),
        graph=graph,
        test_proof=test_proof,
        proposals=[_parse_proposal(p) for p in data.get("proposal", [])],
        project_dir=base,
    )


def _read(path: Path) -> dict:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _find_config() -> Path:
    env = os.environ.get("BISHOP_CONFIG")
    candidates = [Path(env)] if env else []
    candidates += [Path.cwd() / "bishop.toml", Path.home() / ".config" / "bishop" / "config.toml"]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "no bishop config: pass --config, set BISHOP_CONFIG, or create ~/.config/bishop/config.toml"
    )


def load_config(path: Path | None) -> Config:
    path = (path or _find_config()).expanduser().resolve()
    data = _read(path)
    _check_keys("top-level", data, {"include", "factory", "models", "limits", "agent", "project", "notify", "improve"})

    factory = dict(data.get("factory", {}))
    _check_keys("factory", factory, FACTORY_KEYS)
    models = _parse_models(dict(data.get("models", {})))
    limits = _fill("limits", Limits, dict(data.get("limits", {})))
    if not 0 < limits.usage_warn_at <= limits.usage_pause_at <= 1:
        raise ValueError("limits: usage_warn_at and usage_pause_at must satisfy 0 < warn <= pause <= 1")
    if int(factory.get("max_parallel", 2)) not in (1, 2, 3):
        raise ValueError("factory: max_parallel must be 1, 2 or 3")
    executor = factory.get("executor", "any")
    if executor not in EXECUTORS:
        raise ValueError("factory: executor must be any, local or cloud")
    agent = _parse_agent(dict(data.get("agent", {})))
    notify = _fill("notify", Notify, dict(data.get("notify", {})))
    bad = [e for e in notify.on if e not in NOTIFY_EVENTS]
    if bad:
        raise ValueError(f"unknown config value notify.on = {bad!r}")
    if notify.detail not in ("minimal", "full"):
        raise ValueError(f"unknown config value notify.detail = {notify.detail!r}")

    improve = _fill("improve", Improve, dict(data.get("improve", {})))
    if improve.min_count < 2:
        raise ValueError("improve: min_count must be 2 or more")
    if improve.min_refs < 1:
        raise ValueError("improve: min_refs must be 1 or more")
    if improve.window_days < 1:
        raise ValueError("improve: window_days must be 1 or more")
    if improve.max_attempts < 1:
        raise ValueError("improve: max_attempts must be 1 or more")
    if improve.enabled and not re.match(r"^[^/\s]+/[^/\s]+$", improve.harness_repo):
        raise ValueError("improve: harness_repo must be OWNER/REPO when improve is enabled")

    projects = [_parse_project(p, path.parent) for p in data.get("project", [])]
    for rel in data.get("include", []):
        inc = _resolve_path(rel, path.parent)
        inc_data = _read(inc)
        _check_keys("include", inc_data, {"project"})
        projects += [_parse_project(p, inc.parent) for p in inc_data.get("project", [])]
    if not projects:
        raise ValueError("config defines no [[project]]")

    return Config(
        workdir=Path(factory.get("workdir", "~/.bishop")).expanduser().resolve(),
        max_parallel=int(factory.get("max_parallel", 2)),
        trigger_label=factory.get("trigger_label", "bishop"),
        auto_merge=bool(factory.get("auto_merge", False)),
        auto_release=bool(factory.get("auto_release", False)),
        fix_severities=list(factory.get("fix_severities", ["blocker", "major", "minor"])),
        commit_trailer=factory.get("commit_trailer", DEFAULT_TRAILER),
        pr_footer=factory.get("pr_footer", DEFAULT_FOOTER),
        models=models,
        limits=limits,
        agent=agent,
        projects=projects,
        source=path,
        notify=notify,
        max_cost_usd_per_day=float(factory.get("max_cost_usd_per_day", 150.0)),
        max_consecutive_failures=int(factory.get("max_consecutive_failures", 3)),
        improve=improve,
        executor=executor,
        publish_state=bool(factory.get("publish_state", False)),
        trusted_authors=list(factory.get("trusted_authors", [])),
        trusted_labelers=list(factory.get("trusted_labelers", [])),
    )
