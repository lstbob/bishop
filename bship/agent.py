"""Claude Code subprocess wrapper with structured output."""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from bship import shell
from bship.config import Config

ROLE_PREAMBLE = (
    "You are the {role} stage of bship, an unattended software factory. "
    "No human reads your messages during the run. Never ask questions; decide, "
    "and record your decision in the structured output. "
    "Never push, never commit, never call gh; bship does that."
)


@dataclass
class AgentResult:
    data: dict
    text: str
    cost_usd: float
    session_id: str
    raw: dict


class AgentError(RuntimeError):
    pass


def _str_array() -> dict:
    return {"type": "array", "items": {"type": "string"}}


_TEST_ISSUES = {
    "type": "array",
    "items": {
        "type": "object",
        "required": ["file", "reason"],
        "properties": {"file": {"type": "string"}, "reason": {"type": "string"}},
    },
}

SPEC_SCHEMA = {
    "type": "object",
    "required": [
        "decision", "reason", "plan_markdown", "acceptance", "files", "risk",
        "complexity", "complexity_reason", "test_strategy", "tests_to_add",
        "requirements", "features", "ui_impact", "api_impact",
    ],
    "properties": {
        "decision": {"type": "string", "enum": ["go", "needs_human"]},
        "reason": {"type": "string"},
        "plan_markdown": {"type": "string"},
        "acceptance": _str_array(),
        "files": _str_array(),
        "risk": {"type": "string", "enum": ["low", "medium", "high"]},
        "complexity": {"type": "string", "enum": ["simple", "medium", "complex"]},
        "complexity_reason": {"type": "string"},
        "test_strategy": {"type": "string", "enum": ["behaviour_change", "refactor", "docs_or_config"]},
        "tests_to_add": _str_array(),
        "requirements": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "text", "pattern"],
                "properties": {
                    "id": {"type": "string", "pattern": "^REQ-\\d+$"},
                    "text": {"type": "string"},
                    "pattern": {
                        "type": "string",
                        "enum": ["ubiquitous", "event", "state", "unwanted", "optional", "complex"],
                    },
                },
            },
        },
        "features": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["path", "content"],
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            },
        },
        "ui_impact": {"type": "string", "enum": ["none", "changed", "new_elements"]},
        "api_impact": {"type": "boolean"},
    },
}

TESTS_SCHEMA = {
    "type": "object",
    "required": ["status", "summary", "files", "scenario_map"],
    "properties": {
        "status": {"type": "string", "enum": ["done", "blocked"]},
        "summary": {"type": "string"},
        "files": _str_array(),
        "scenario_map": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["scenario", "tests"],
                "properties": {"scenario": {"type": "string"}, "tests": _str_array()},
            },
        },
    },
}

IMPL_SCHEMA = {
    "type": "object",
    "required": [
        "status", "summary", "commit_subject", "pr_body", "tests", "notes_for_reviewer", "next_steps",
    ],
    "properties": {
        "next_steps": {"type": "string"},
        "test_issues": _TEST_ISSUES,
        "status": {"type": "string", "enum": ["done", "blocked"]},
        "summary": {"type": "string"},
        "commit_subject": {"type": "string"},
        "pr_body": {"type": "string"},
        "tests": _str_array(),
        "notes_for_reviewer": {"type": "string"},
    },
}

REVIEW_SCHEMA = {
    "type": "object",
    "required": ["verdict", "summary", "findings"],
    "properties": {
        "verdict": {"type": "string", "enum": ["approve", "changes_requested"]},
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["severity", "file", "line", "title", "detail", "fix"],
                "properties": {
                    "severity": {"type": "string", "enum": ["blocker", "major", "minor", "nit"]},
                    "file": {"type": "string"},
                    "line": {"type": "integer"},
                    "title": {"type": "string"},
                    "detail": {"type": "string"},
                    "fix": {"type": "string"},
                },
            },
        },
    },
}

FIX_SCHEMA = {
    "type": "object",
    "required": ["status", "summary", "commit_subject", "addressed", "not_addressed", "next_steps"],
    "properties": {
        "next_steps": {"type": "string"},
        "test_issues": _TEST_ISSUES,
        "status": {"type": "string", "enum": ["done", "blocked"]},
        "summary": {"type": "string"},
        "commit_subject": {"type": "string"},
        "addressed": _str_array(),
        "not_addressed": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["title", "reason"],
                "properties": {"title": {"type": "string"}, "reason": {"type": "string"}},
            },
        },
    },
}


def call(
    *,
    cfg: Config,
    role: str,
    model: str,
    prompt: str,
    schema: dict,
    cwd: Path,
    add_dirs: list[Path],
    read_only: bool,
    log_path: Path,
    timeout: int,
) -> AgentResult:
    cmd = [
        cfg.agent.claude_bin, "-p", "--model", model,
        "--output-format", "json", "--json-schema", json.dumps(schema),
        "--permission-mode", cfg.agent.permission_mode, "--permission-prompts", "none",
        "--effort", cfg.agent.effort, "--no-session-persistence",
        "--append-system-prompt", ROLE_PREAMBLE.format(role=role),
    ]
    for d in add_dirs:
        cmd += ["--add-dir", str(d)]
    if cfg.limits.max_budget_usd > 0:
        cmd += ["--max-budget-usd", str(cfg.limits.max_budget_usd)]
    if read_only:
        cmd += ["--disallowedTools", "Edit", "Write", "NotebookEdit",
                "Bash(git push*)", "Bash(git commit*)", "Bash(gh *)"]
    else:
        cmd += ["--disallowedTools", "Bash(git push*)", "Bash(git commit*)", "Bash(gh *)"]

    env = {**os.environ, "BSHIP_ROLE": role}
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = shell.run(cmd, cwd=cwd, input=prompt, timeout=timeout, check=False, env=env)
    except subprocess.TimeoutExpired as exc:
        log_path.write_text(f"timed out after {timeout}s\n")
        raise AgentError(f"{role} agent timed out after {timeout}s") from exc

    log_path.write_text(proc.stdout if proc.stdout else (proc.stderr or ""))
    failure = f"{role} agent failed: "
    if proc.returncode != 0:
        raise AgentError(failure + shell.tail(proc.stderr or proc.stdout or "", 30))
    try:
        raw = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AgentError(failure + shell.tail(proc.stdout or proc.stderr or "", 30)) from exc
    if not isinstance(raw, dict) or raw.get("is_error") or not isinstance(raw.get("structured_output"), dict):
        raise AgentError(failure + shell.tail(proc.stdout or "", 30))
    return AgentResult(
        data=raw["structured_output"],
        text=raw.get("result", ""),
        cost_usd=float(raw.get("total_cost_usd") or 0),
        session_id=raw.get("session_id", ""),
        raw=raw,
    )
