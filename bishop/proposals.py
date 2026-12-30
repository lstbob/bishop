"""Backlog proposals that a project defines in its configuration."""
from __future__ import annotations

from bishop.config import Proposal, expand, solution_stem
from bishop.globs import glob_match


def is_done(proposal: Proposal, files: list[str]) -> bool:
    return any(glob_match(f, proposal.done_glob) for f in files)


def render_body(proposal: Proposal, repo: str, files: list[str]) -> str:
    return expand(proposal.body, repo, solution_stem(f for f in files if "/" not in f) or repo)
