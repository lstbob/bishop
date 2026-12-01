import unittest
from types import SimpleNamespace
from unittest import mock

from bishop import gh, pipeline
from bishop.gh import TrustFacts
from bishop.graph import Stop
from bishop.pipeline import Factory
from bishop.state import RunState


def data(author, edits, timeline):
    return {"data": {"repository": {"issue": {
        "author": {"login": author},
        "userContentEdits": {"nodes": [{"editor": {"login": e}} for e in edits]},
        "timelineItems": {"nodes": timeline},
    }}}}


def labeled(label, actor):
    return {"__typename": "LabeledEvent", "actor": {"login": actor}, "label": {"name": label}}


def renamed(actor):
    return {"__typename": "RenamedTitleEvent", "actor": {"login": actor}}


class ParseTests(unittest.TestCase):
    def test_parse_collects_author_editors_and_last_labeler(self):
        timeline = [labeled("bishop", "x"), renamed("c"), labeled("bug", "y"), labeled("bishop", "z")]
        facts = gh.parse_trust_facts(data("a", ["a", "b"], timeline), "bishop")
        self.assertEqual(facts.author, "a")
        self.assertEqual(facts.editors, {"b", "c"})
        self.assertEqual(facts.labeler, "z")

    def test_parse_without_label_event(self):
        facts = gh.parse_trust_facts(data("a", [], [labeled("bug", "y")]), "bishop")
        self.assertIsNone(facts.labeler)


class CheckTrustTests(unittest.TestCase):
    def check(self, facts, authors=("o",), labelers=("o",)):
        cfg = SimpleNamespace(trigger_label="bishop", trusted_authors=list(authors), trusted_labelers=list(labelers))
        f = Factory.__new__(Factory)
        f.cfg = cfg
        ctx = SimpleNamespace(st=RunState("o", "r", 1), project=SimpleNamespace(owner="o"))
        with mock.patch.object(pipeline.gh, "issue_trust_facts", return_value=facts):
            f.check_trust(ctx)

    def assert_stops(self, facts, login, **kw):
        with self.assertRaises(Stop) as cm:
            self.check(facts, **kw)
        self.assertEqual(cm.exception.stage, "needs_human")
        self.assertIn(login, cm.exception.reason)

    def test_trusted_issue_passes(self):
        self.check(TrustFacts("o", set(), "o"))

    def test_untrusted_author_stops(self):
        self.assert_stops(TrustFacts("evil", set(), "o"), "evil")

    def test_untrusted_editor_stops(self):
        self.assert_stops(TrustFacts("o", {"evil"}, "o"), "evil")

    def test_untrusted_labeler_stops(self):
        self.assert_stops(TrustFacts("o", set(), "evil"), "evil")

    def test_missing_labeler_stops(self):
        self.assert_stops(TrustFacts("o", set(), None), "nobody")

    def test_empty_lists_mean_project_owner(self):
        self.check(TrustFacts("o", set(), "o"), authors=(), labelers=())
        self.assert_stops(TrustFacts("p", set(), "o"), "p", authors=(), labelers=())


if __name__ == "__main__":
    unittest.main()
