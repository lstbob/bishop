"""Stage functions and the default graph."""
from __future__ import annotations

from bishop import graph, shell
from bishop.graph import Stop
from bishop.stages import (
    ci, context, converge, finish, pr, red_check, review, security, spec, spec_gate, spec_lint,
    sync, tests_first, triage, workspace,
)

FNS = {
    "triage": triage.run,
    "workspace": workspace.run,
    "context": context.run,
    "spec": spec.run,
    "spec_lint": spec_lint.run,
    "spec_gate": spec_gate.run,
    "tests_first": tests_first.run,
    "red_check": red_check.run,
    "converge": converge.run,
    "review": review.run,
    "security_review": security.run,
    "pr": pr.run,
    "ci": ci.run,
    "ci_fix": ci.fix,
    "sync": sync.run,
    "finish": finish.run,
}


def _extra_node(name: str, cmds: list[str]):
    def run(f, ctx) -> str:
        for cmd in cmds:
            code, out = shell.run_shell(cmd, ctx.wt, f.cfg.limits.stage_timeout_sec, base=f.gate_base_env())
            if code != 0:
                raise Stop("needs_human", f"{name} failed: {shell.tail(out, 10)}")
        return "ok"

    return run


def default_graph(project) -> graph.Graph:
    return graph.build(FNS, project.graph, _extra_node)
