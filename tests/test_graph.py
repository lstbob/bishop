import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bishop import graph
from bishop.config import GraphCfg
from bishop.graph import Edge, Graph, Node, Stop
from bishop.state import RunState


def fixture(tmp, max_visits=12):
    f = SimpleNamespace(cfg=SimpleNamespace(limits=SimpleNamespace(max_node_visits=max_visits, max_run_minutes=0)))
    ctx = SimpleNamespace(st=RunState("o", "r", 1), rd=Path(tmp), entered_at=0.0)
    return f, ctx


def make(labels):
    order = []

    def fn(name):
        def run(f, ctx):
            order.append(name)
            seq = labels.get(name)
            return seq.pop(0) if seq else None
        return run

    return order, fn


class GraphTest(unittest.TestCase):
    def three(self, fn):
        nodes = [Node("a", fn("a"), "script", "triaged"), Node("b", fn("b"), "model", "specified"),
                 Node("c", fn("c"), "human")]
        edges = [Edge("a", "ok", "b"), Edge("b", "ok", "c"), Edge("b", "retry", "a"), Edge("c", "ok", "END")]
        return Graph(nodes, edges, "a")

    def test_validate(self):
        g = Graph([Node("a", None, "script"), Node("z", None, "script")],
                  [Edge("a", "ok", "q"), Edge("a", "ok", "END"), Edge("x", "ok", "a")], "a")
        text = "\n".join(g.validate())
        self.assertIn("unknown node q", text)
        self.assertIn("duplicate edge a --ok-->", text)
        self.assertIn("node z has no ok edge", text)
        self.assertIn("node z is unreachable", text)
        self.assertIn("unknown node x", text)

    def test_default_is_valid(self):
        g = graph.build({n: None for n, _, _ in graph.TOPOLOGY})
        self.assertEqual(g.validate(), [])

    def test_follows_labels_and_checkpoints(self):
        order, fn = make({"b": ["retry", None]})
        with tempfile.TemporaryDirectory() as d:
            f, ctx = fixture(d)
            self.three(fn).run(f, ctx)
        self.assertEqual(order, ["a", "b", "a", "b", "c"])
        self.assertEqual(ctx.st.stage, "specified")
        self.assertEqual(ctx.st.node, "END")
        self.assertEqual(ctx.st.visits["a"], 2)
        self.assertEqual(ctx.st.history[0]["node"], "a")

    def test_resume_and_stop_after(self):
        order, fn = make({})
        with tempfile.TemporaryDirectory() as d:
            f, ctx = fixture(d)
            self.three(fn).run(f, ctx, resume_from="b", stop_after="specified")
        self.assertEqual(order, ["b"])
        self.assertEqual(ctx.st.node, "c")

    def test_missing_edge(self):
        order, fn = make({"a": ["weird"]})
        with tempfile.TemporaryDirectory() as d:
            f, ctx = fixture(d)
            with self.assertRaisesRegex(RuntimeError, "no edge a --weird-->"):
                self.three(fn).run(f, ctx)

    def test_max_visits(self):
        order, fn = make({"b": ["retry"] * 10})
        with tempfile.TemporaryDirectory() as d:
            f, ctx = fixture(d, max_visits=3)
            with self.assertRaises(Stop) as caught:
                self.three(fn).run(f, ctx)
        self.assertIn("node a ran 3 times", caught.exception.reason)

    def test_waiting_keeps_node(self):
        def gate(f, ctx):
            ctx.st.advance("waiting")
            return "waiting"

        nodes = [Node("g", gate, "human")]
        g = Graph(nodes, [Edge("g", "ok", "END"), Edge("g", "waiting", "END")], "g")
        with tempfile.TemporaryDirectory() as d:
            f, ctx = fixture(d)
            g.run(f, ctx)
        self.assertEqual(ctx.st.node, "g")

    def test_mermaid_exact(self):
        order, fn = make({})
        expected = "\n".join([
            "flowchart TD",
            "    a[a]",
            "    b([b])",
            "    c{{c}}",
            "    END((END))",
            "    a --> b",
            "    b --> c",
            "    b -->|retry| a",
            "    c --> END",
        ])
        self.assertEqual(self.three(fn).to_mermaid(), expected)

    def test_skip_override(self):
        fns = {n: None for n, _, _ in graph.TOPOLOGY}
        g = graph.build(fns, GraphCfg(skip=["spec_gate"]))
        self.assertNotIn("spec_gate", g.nodes)
        self.assertEqual(g.next_node("spec_lint", "ok"), "tests_first")
        self.assertEqual(g.validate(), [])

    def test_extra_node(self):
        fns = {n: None for n, _, _ in graph.TOPOLOGY}
        cfg = GraphCfg(extra=[{"after": "converge", "name": "license-check", "run": ["true"]}])
        g = graph.build(fns, cfg)
        self.assertEqual(g.next_node("converge", "ok"), "license-check")
        self.assertEqual(g.next_node("license-check", "ok"), "review")
        self.assertEqual(g.nodes["license-check"].kind, "script")
        self.assertEqual(g.validate(), [])

    def test_invalid_override_rejected(self):
        with self.assertRaises(ValueError):
            graph.check_overrides(GraphCfg(skip=["nope"]))
        with self.assertRaises(ValueError):
            graph.check_overrides(GraphCfg(extra=[{"after": "nope", "name": "x", "run": ["true"]}]))
        with self.assertRaises(ValueError):
            graph.check_overrides(GraphCfg(extra=[{"after": "converge", "name": "x"}]))


if __name__ == "__main__":
    unittest.main()
