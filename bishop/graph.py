"""Directed graph runner for the pipeline stages."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import time
from datetime import datetime
from typing import Callable

from bishop import state


clock = time.monotonic


class Stop(Exception):
    def __init__(self, stage: str, reason: str, publish_work: bool = True):
        super().__init__(reason)
        self.stage = stage
        self.reason = reason
        self.publish_work = publish_work


@dataclass
class Node:
    name: str
    fn: Callable
    kind: str
    checkpoint: str | None = None


@dataclass
class Edge:
    src: str
    label: str
    dst: str


class Graph:
    def __init__(self, nodes: list[Node], edges: list[Edge], start: str):
        self.nodes = {n.name: n for n in nodes}
        self.order = [n.name for n in nodes]
        self.edges = edges
        self.start = start

    def next_node(self, node: str, label: str) -> str | None:
        for edge in self.edges:
            if edge.src == node and edge.label == label:
                return edge.dst
        return None

    def validate(self) -> list[str]:
        errors: list[str] = []
        known = set(self.nodes)
        if self.start not in known:
            errors.append(f"unknown start node {self.start}")
        seen: set[tuple[str, str]] = set()
        for e in self.edges:
            if e.src not in known:
                errors.append(f"edge from unknown node {e.src}")
            if e.dst not in known and e.dst != "END":
                errors.append(f"edge to unknown node {e.dst}")
            if (e.src, e.label) in seen:
                errors.append(f"duplicate edge {e.src} --{e.label}-->")
            seen.add((e.src, e.label))
        for name in self.order:
            if self.next_node(name, "ok") is None:
                errors.append(f"node {name} has no ok edge")
        reachable = {self.start}
        queue = deque([self.start])
        while queue:
            cur = queue.popleft()
            for e in self.edges:
                if e.src == cur and e.dst in known and e.dst not in reachable:
                    reachable.add(e.dst)
                    queue.append(e.dst)
        errors += [f"node {n} is unreachable" for n in self.order if n not in reachable]
        return errors

    def run(
        self, f, ctx, resume_from: str | None = None, stop_after: str | None = None,
        on_step: Callable[[], None] | None = None,
    ) -> None:
        st = ctx.st
        limit = f.cfg.limits.max_node_visits
        node = resume_from if resume_from in self.nodes else self.start
        max_minutes = f.cfg.limits.max_run_minutes
        while node != "END":
            if max_minutes:
                used = st.active_seconds + (clock() - ctx.entered_at)
                if used > max_minutes * 60:
                    raise Stop(
                        "needs_human",
                        f"the run used {int(used // 60)} minutes, above the limit of {max_minutes}",
                    )
            current = self.nodes[node]
            st.visits[node] = st.visits.get(node, 0) + 1
            if st.visits[node] > limit:
                raise Stop("needs_human", f"node {node} ran {st.visits[node] - 1} times")
            try:
                label = current.fn(f, ctx) or "ok"
            except Stop as stop:
                if stop.stage == "waiting":
                    st.visits[node] -= 1
                raise
            nxt = self.next_node(node, label)
            if nxt is None:
                raise RuntimeError(f"no edge {node} --{label}-->")
            keep = nxt == "END" and st.stage == "waiting"
            st.node = node if keep else nxt
            st.history.append({
                "at": datetime.now().isoformat(timespec="seconds"), "node": node, "label": label,
            })
            if label == "ok" and current.checkpoint:
                st.advance(current.checkpoint, f"after {node}")
            state.save(st, ctx.rd)
            if on_step:
                on_step()
            if label == "ok" and current.checkpoint and stop_after and _reached(
                current.checkpoint, stop_after
            ):
                return
            node = nxt

    def to_mermaid(self) -> str:
        def ident(name: str) -> str:
            return name.replace("-", "_")

        shapes = {"script": "[{}]", "model": "([{}])", "human": "{{{{{}}}}}"}
        lines = ["flowchart TD"]
        for name in self.order:
            shape = shapes.get(self.nodes[name].kind, "[{}]").format(name)
            lines.append(f"    {ident(name)}{shape}")
        if any(e.dst == "END" for e in self.edges):
            lines.append("    END((END))")
        for e in self.edges:
            arrow = "-->" if e.label == "ok" else f"-->|{e.label}|"
            lines.append(f"    {ident(e.src)} {arrow} {ident(e.dst)}")
        return "\n".join(lines)

    def to_text(self) -> str:
        return "\n".join(f"{e.src} --{e.label}--> {e.dst}" for e in self.edges)


def _reached(checkpoint: str, until: str) -> bool:
    order = state.STAGES
    return checkpoint in order and until in order and order.index(checkpoint) >= order.index(until)


TOPOLOGY: list[tuple[str, str, str | None]] = [
    ("triage", "script", "triaged"),
    ("workspace", "script", None),
    ("context", "script", None),
    ("spec", "model", None),
    ("spec_lint", "script", "specified"),
    ("spec_gate", "human", None),
    ("tests_first", "model", None),
    ("red_check", "script", "tests_written"),
    ("converge", "model", "gated"),
    ("review", "model", "reviewed"),
    ("security_review", "model", None),
    ("pr", "script", "pr_open"),
    ("ci", "script", "ci_passed"),
    ("ci_fix", "model", None),
    ("sync", "model", None),
    ("finish", "script", None),
]

DEFAULT_EDGES = [
    Edge("triage", "ok", "workspace"), Edge("workspace", "ok", "context"),
    Edge("context", "ok", "spec"), Edge("spec", "ok", "spec_lint"),
    Edge("spec_lint", "errors", "spec"), Edge("spec_lint", "ok", "spec_gate"),
    Edge("spec_gate", "ok", "tests_first"), Edge("spec_gate", "waiting", "END"),
    Edge("spec_gate", "revise", "spec"),
    Edge("tests_first", "ok", "red_check"), Edge("tests_first", "skip", "converge"),
    Edge("red_check", "not_red", "tests_first"), Edge("red_check", "ok", "converge"),
    Edge("converge", "ok", "review"),
    Edge("review", "findings", "converge"), Edge("review", "ok", "security_review"),
    Edge("security_review", "findings", "converge"), Edge("security_review", "ok", "pr"),
    Edge("pr", "ok", "ci"), Edge("ci", "failed", "ci_fix"), Edge("ci_fix", "ok", "ci"),
    Edge("ci", "ok", "sync"), Edge("sync", "ok", "finish"), Edge("sync", "updated", "ci"),
    Edge("finish", "ok", "END"),
]


def build(fns: dict[str, Callable], cfg=None, extra_fn=None) -> Graph:
    """Default graph with the project overrides (skip, extra) applied."""
    nodes = [Node(n, fns[n], kind, cp) for n, kind, cp in TOPOLOGY]
    edges = [Edge(e.src, e.label, e.dst) for e in DEFAULT_EDGES]
    start = "triage"
    skip = list(cfg.skip) if cfg else []
    for name in skip:
        out = next((e.dst for e in edges if e.src == name and e.label == "ok"), None)
        if out is None:
            raise ValueError(f"graph.skip: unknown node {name}")
        edges = [e for e in edges if e.src != name]
        for e in edges:
            if e.dst == name:
                e.dst = out
        nodes = [n for n in nodes if n.name != name]
        if start == name:
            start = out
    for item in (cfg.extra if cfg else []):
        after, name, cmds = item.get("after"), item.get("name"), item.get("run", [])
        if not after or not name or not cmds:
            raise ValueError("graph.extra needs after, name and run")
        target = next((e for e in edges if e.src == after and e.label == "ok"), None)
        if target is None:
            raise ValueError(f"graph.extra: unknown node {after}")
        fn = extra_fn(name, list(cmds)) if extra_fn else (lambda f, ctx: "ok")
        nodes.append(Node(name, fn, "script"))
        edges.append(Edge(name, "ok", target.dst))
        target.dst = name
    return Graph(nodes, edges, start)


def check_overrides(cfg) -> None:
    dummy = {name: (lambda f, ctx: "ok") for name, _, _ in TOPOLOGY}
    errors = build(dummy, cfg).validate()
    if errors:
        raise ValueError("invalid graph overrides: " + "; ".join(errors))
