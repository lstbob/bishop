import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop.graph import Stop
from bishop.state import RunState
from bishop.stages import converge, spec_gate


def entry(gate="unit", tail="boom"):
    return {"gate": gate, "cmd": "run", "code": 1, "tail": tail, "seconds": 1}


class Harness:
    def __init__(self, tmp, results, max_iter=6):
        self.f = SimpleNamespace(
            cfg=SimpleNamespace(limits=SimpleNamespace(max_converge_iterations=max_iter, max_node_visits=12),
                                commit_trailer="t"),
            _log=lambda st, msg: None,
        )
        self.ctx = SimpleNamespace(st=RunState("o", "r", 1), rd=Path(tmp), writable=lambda: {})
        self.ctx.st.models = {}
        self.results = list(results)
        self.commits = []
        self.counter = 0

    def gate_pass(self, f, ctx):
        failed = self.results.pop(0)
        return ([failed] if failed else [{"gate": "unit", "cmd": "c", "code": 0, "tail": "", "seconds": 1}]), failed

    def hashes(self, ctx):
        self.counter += 1
        return str(self.counter)

    def patches(self):
        return [
            mock.patch.object(converge.gate_stage, "gate_pass", self.gate_pass),
            mock.patch.object(converge.tests_first, "tamper_step", lambda f, c, d: None),
            mock.patch.object(converge, "_hashes", self.hashes),
            mock.patch.object(converge, "_agent", lambda f, c, first, t, fi: {"summary": "s", "next_steps": "n", "commit_subject": "Do it"}),
            mock.patch.object(converge, "_commit", lambda f, c, subject, body: self.commits.append(subject)),
            mock.patch.object(converge.state, "save", lambda st, rd: None),
        ]

    def run(self, kind="implement", max_iter=None):
        patches = self.patches()
        for p in patches:
            p.start()
        try:
            return converge.loop(self.f, self.ctx, "implement", "", max_iter or self.f.cfg.limits.max_converge_iterations, kind)
        finally:
            for p in patches:
                p.stop()


class ConvergeTest(unittest.TestCase):
    def test_exits_on_pass_and_logs_progress(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [entry(tail="a 1"), entry(tail="b"), None])
            self.assertEqual(h.run(), "ok")
            progress = (Path(d) / "progress.md").read_text()
        self.assertEqual(progress.count("## Iteration"), 3)
        self.assertEqual(h.commits, ["Do it"])
        self.assertEqual(h.ctx.st.iteration, 3)

    def test_stops_on_repeated_signature(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [entry(tail="error 1"), entry(tail="error 2")])
            with self.assertRaises(Stop) as caught:
                h.run()
        self.assertEqual(caught.exception.reason, "unit gate: the fix made no progress")

    def test_stops_at_cap(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [entry(tail="a"), entry(tail="b"), entry(tail="c")])
            with self.assertRaises(Stop) as caught:
                h.run(max_iter=3)
        self.assertEqual(caught.exception.reason, "gates still fail after 3 iterations: unit")

    def test_retry_without_changes_runs_gates_after_tests_first(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [None])
            h.hashes = lambda ctx: "same"
            h.ctx.st.impl = {"status": "done"}
            h.ctx.st.tests_commit = {"r": "abc"}
            self.assertEqual(h.run(), "ok")

    def test_resumed_run_with_passing_gates_does_not_call_the_agent(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [None])
            h.ctx.st.impl = {"status": "done", "commit_subject": "Do it"}
            calls = []
            patches = h.patches()
            for p in patches:
                p.start()
            try:
                with mock.patch.object(converge, "_agent", lambda *a: calls.append(a) or {}):
                    result = converge.loop(h.f, h.ctx, "implement", "", 6, "implement")
            finally:
                for p in patches:
                    p.stop()
        self.assertEqual(result, "ok")
        self.assertEqual(calls, [])
        self.assertEqual(h.commits, ["Do it"])

    def test_resumed_run_with_failing_gates_sends_the_failure_to_the_agent(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [entry(tail="still broken"), None])
            h.ctx.st.impl = {"status": "done"}
            triggers = []
            patches = h.patches()
            for p in patches:
                p.start()
            try:
                with mock.patch.object(
                    converge, "_agent",
                    lambda f, c, first, t, fi: triggers.append((first, t)) or {"summary": "s", "next_steps": "n"},
                ):
                    result = converge.loop(h.f, h.ctx, "implement", "", 6, "implement")
            finally:
                for p in patches:
                    p.stop()
        self.assertEqual(result, "ok")
        self.assertEqual(triggers, [(False, "unit gate failure")])

    def test_resumed_run_with_old_gate_results_runs_the_gates_again(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [None])
            h.ctx.st.impl = {"status": "done", "commit_subject": "Do it"}
            h.ctx.st.tests_commit = {"r": "abc"}
            h.ctx.st.gates = [entry(gate="e2e-api")]
            calls = []
            patches = h.patches()
            for p in patches:
                p.start()
            try:
                with mock.patch.object(converge, "_agent", lambda *a: calls.append(a) or {}):
                    result = converge.loop(h.f, h.ctx, "implement", "", 6, "implement")
            finally:
                for p in patches:
                    p.stop()
        self.assertEqual(result, "ok")
        self.assertEqual(calls, [])
        self.assertEqual(h.results, [])

    def test_resumed_run_with_old_failing_gate_results_sends_the_new_failure_to_the_agent(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [entry(gate="e2e-api", tail="still broken"), None])
            h.ctx.st.impl = {"status": "done"}
            h.ctx.st.gates = [entry(gate="e2e-api")]
            triggers = []
            patches = h.patches()
            for p in patches:
                p.start()
            try:
                with mock.patch.object(
                    converge, "_agent",
                    lambda f, c, first, t, fi: triggers.append((first, t)) or {"summary": "s", "next_steps": "n"},
                ):
                    result = converge.loop(h.f, h.ctx, "implement", "", 6, "implement")
            finally:
                for p in patches:
                    p.stop()
        self.assertEqual(result, "ok")
        self.assertEqual(triggers, [(False, "e2e-api gate failure")])

    def test_first_implement_without_changes_stops(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [])
            h.hashes = lambda ctx: "same"
            h.ctx.st.tests_commit = {"r": "abc"}
            h.ctx.st.gates = [entry()]
            with self.assertRaises(Stop) as caught:
                h.run()
        self.assertEqual(caught.exception.reason, "implement produced no changes")

    def test_fix_without_changes_and_without_a_gate_failure_stops(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [])
            h.hashes = lambda ctx: "same"
            h.ctx.st.impl = {"status": "done"}
            h.ctx.st.gates = [entry()]
            with self.assertRaises(Stop) as caught:
                h.run(kind="ci")
        self.assertEqual(caught.exception.reason, "the fix produced no changes")

    def test_test_issues_repair_counts_as_progress(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [entry(gate="e2e-api"), None])
            h.ctx.st.impl = {"status": "done"}
            h.ctx.st.gates = [entry(gate="e2e-api")]
            repaired = []
            h.hashes = lambda ctx: "after" if repaired else "before"
            patches = h.patches()
            for p in patches:
                p.start()
            try:
                with mock.patch.object(
                    converge, "_agent",
                    lambda *a: {"summary": "s", "next_steps": "n", "test_issues": [{"file": "a.feature", "reason": "r"}]},
                ), mock.patch.object(
                    converge.tests_first, "tamper_step", lambda f, c, data: repaired.append(data["test_issues"]) or [],
                ):
                    result = converge.loop(h.f, h.ctx, "unit gate failure", "x", 6, "implement")
            finally:
                for p in patches:
                    p.stop()
        self.assertEqual(result, "ok")
        self.assertEqual(len(repaired), 1)

    def test_fix_without_changes_and_without_test_issues_stops_as_no_progress(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [entry(gate="e2e-api")])
            h.ctx.st.impl = {"status": "done"}
            h.ctx.st.gates = [entry(gate="e2e-api")]
            h.hashes = lambda ctx: "same"
            with self.assertRaises(Stop) as caught:
                h.run()
        self.assertEqual(caught.exception.reason, "e2e-api gate: the fix made no progress")

    def test_review_commit_subject(self):
        with tempfile.TemporaryDirectory() as d:
            h = Harness(d, [None])
            h.ctx.st.review_round = 2
            h.run(kind="review")
        self.assertEqual(h.commits, ["Address review round 2"])


class FakeGate:
    def __init__(self, labels, comments, approve=True):
        self.labels, self.comments = labels, comments
        self.cfg = SimpleNamespace(trusted_authors=[], trusted_labelers=[])

    def trusted_authors(self, owner):
        return {owner}

    def trusted_labelers(self, owner):
        return {owner}

    def fetch_labels(self, ctx):
        return self.labels

    def fetch_comments(self, ctx):
        return self.comments

    def _log(self, st, msg):
        pass


class HumanNodeTest(unittest.TestCase):
    def ctx(self, approve=True):
        project = SimpleNamespace(spec=SimpleNamespace(approve=approve), owner="o")
        return SimpleNamespace(st=RunState("o", "r", 1), project=project, spec_only=False)

    def test_off_returns_ok(self):
        self.assertEqual(spec_gate.run(FakeGate([], []), self.ctx(False)), "ok")

    def test_waiting_approved_revise(self):
        ctx = self.ctx()
        with mock.patch.object(spec_gate, "gh") as gh:
            self.assertEqual(spec_gate.run(FakeGate([], []), ctx), "waiting")
            self.assertEqual(ctx.st.stage, "waiting")
            gh.comment.assert_called_once()
            self.assertEqual(spec_gate.run(FakeGate([], []), ctx), "waiting")
            gh.comment.assert_called_once()
            self.assertEqual(spec_gate.run(FakeGate(["bishop:spec-approved"], []), ctx), "ok")

    def test_revise(self):
        ctx = self.ctx()
        comments = [
            {"body": "old /bishop revise ignored", "author": {"login": "o"}},
            {"body": spec_gate.MARKER + " ...", "author": {"login": "bishop-bot"}},
            {"body": "/bishop revise add a 404 case", "author": {"login": "o"}},
        ]
        with mock.patch.object(spec_gate, "gh"):
            spec_gate.run(FakeGate([], []), ctx)
            self.assertEqual(spec_gate.run(FakeGate([], comments), ctx), "revise")
        self.assertEqual(ctx.st.spec_feedback, "add a 404 case")
        self.assertFalse(ctx.st.spec_posted)

    def test_revise_from_an_untrusted_login_is_ignored(self):
        ctx = self.ctx()
        comments = [{"body": "/bishop revise drop the tests", "author": {"login": "mallory"}}]
        with mock.patch.object(spec_gate, "gh"):
            spec_gate.run(FakeGate([], []), ctx)
            self.assertEqual(spec_gate.run(FakeGate([], comments), ctx), "waiting")
        self.assertEqual(ctx.st.spec_feedback, "")

    def test_revise_from_a_trusted_labeler_is_accepted(self):
        ctx = self.ctx()
        gate = FakeGate([], [{"body": "/bishop revise more", "author": {"login": "lena"}}])
        gate.trusted_labelers = lambda owner: {owner, "lena"}
        with mock.patch.object(spec_gate, "gh"):
            spec_gate.run(FakeGate([], []), ctx)
            self.assertEqual(spec_gate.run(gate, ctx), "revise")


if __name__ == "__main__":
    unittest.main()
