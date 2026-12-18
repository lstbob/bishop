import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gh, graph, publish
from bishop.state import RunState

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def parse(body: str) -> dict:
    start = body.index(publish.MARKER) + len(publish.MARKER)
    return json.loads(body[start:-len(" -->")])


class PublishTest(unittest.TestCase):
    def test_disabled_calls_nothing(self):
        st = RunState("o", "r", 1)
        with mock.patch.object(publish.gh, "create_comment") as create, \
                mock.patch.object(publish.gh, "update_comment") as update:
            publish.publish(st, False, NOW)
        create.assert_not_called()
        update.assert_not_called()

    def test_first_publish_creates_comment(self):
        st = RunState("o", "r", 1)
        with mock.patch.object(publish.gh, "create_comment", return_value=55) as create:
            publish.publish(st, True, NOW)
        create.assert_called_once_with("o", "r", 1, publish.render(st, NOW))
        self.assertEqual(st.status_comment, 55)

    def test_second_publish_updates_comment(self):
        st = RunState("o", "r", 1)
        st.status_comment = 77
        with mock.patch.object(publish.gh, "create_comment") as create, \
                mock.patch.object(publish.gh, "update_comment") as update:
            publish.publish(st, True, NOW)
        update.assert_called_once_with("o", "r", 77, publish.render(st, NOW))
        create.assert_not_called()

    def test_failure_is_logged_not_raised(self):
        st = RunState("o", "r", 1)
        logs = []
        with mock.patch.object(publish.gh, "create_comment", side_effect=RuntimeError("boom")):
            publish.publish(st, True, NOW, logs.append)
        self.assertEqual(len(logs), 1)
        self.assertIn("status comment failed", logs[0])

    def test_render_has_summary_and_payload(self):
        st = RunState("o", "r", 1, stage="triaged", node="spec")
        body = publish.render(st, NOW)
        self.assertTrue(body.startswith("**bishop status:** step `spec`, stage `triaged`"))
        self.assertIn(publish.MARKER, body)
        data = parse(body)
        self.assertEqual(data["node"], "spec")
        self.assertEqual(data["number"], 1)

    def test_render_links_the_prs(self):
        st = RunState("o", "r", 1, stage="done", node="finish")
        st.prs = {"r": 5, "e2e": 6}
        body = publish.render(st, NOW)
        self.assertIn(
            "**PR:** [r#5](https://github.com/o/r/pull/5) · [e2e#6](https://github.com/o/e2e/pull/6)", body
        )
        self.assertEqual(parse(body)["prs"], {"r": 5, "e2e": 6})

    def test_render_without_pr_says_none_yet(self):
        st = RunState("o", "r", 1, stage="needs_human", node="converge")
        self.assertIn("**PR:** none yet", publish.render(st, NOW))

    def test_arrow_in_note_does_not_close_comment(self):
        st = RunState("o", "r", 1)
        st.history.append({"at": "2026-12-01T10:00:00+00:00", "node": "a", "label": "ok", "note": "a --> b"})
        body = publish.render(st, NOW)
        self.assertEqual(body.count("-->"), 1)
        self.assertEqual(parse(body)["history"][0]["note"], "a --> b")

    def test_snapshot_adds_zone_without_mutation(self):
        st = RunState("o", "r", 1, started_at="2026-12-01T21:15:36")
        st.history.append({"at": "2026-12-01T21:15:40", "node": "triage", "label": "ok"})
        data = publish.snapshot(st)
        self.assertIsNotNone(datetime.fromisoformat(data["started_at"]).tzinfo)
        self.assertIsNotNone(datetime.fromisoformat(data["history"][0]["at"]).tzinfo)
        self.assertEqual(st.history[0]["at"], "2026-12-01T21:15:40")
        self.assertEqual(st.started_at, "2026-12-01T21:15:36")

    def test_graph_run_calls_on_step_for_each_node(self):
        ok = lambda f, ctx: "ok"
        g = graph.Graph(
            [graph.Node("a", ok, "script"), graph.Node("b", ok, "script")],
            [graph.Edge("a", "ok", "b"), graph.Edge("b", "ok", "END")],
            "a",
        )
        f = SimpleNamespace(cfg=SimpleNamespace(limits=SimpleNamespace(max_node_visits=3, max_run_minutes=0)))
        steps = []
        with tempfile.TemporaryDirectory() as d:
            ctx = SimpleNamespace(st=RunState("o", "r", 1), rd=Path(d), entered_at=0.0)
            g.run(f, ctx, on_step=lambda: steps.append(1))
        self.assertEqual(len(steps), 2)


class CleanCommentTest(unittest.TestCase):
    def test_create_comment_redacts_the_body(self):
        with mock.patch.object(gh, "_gh", return_value='{"id": 1}') as run:
            gh.create_comment("o", "r", 1, "key ghp_" + "a" * 36)
        self.assertNotIn("ghp_", run.call_args.kwargs["input"])
