import unittest

from bishop.config import Project
from bishop.gh import Issue
from bishop.triage import dependency_refs, estimate, triage

BODY = "x" * 60


def issue(**kw):
    base = dict(owner="o", repo="r", number=7, title="Fix it", body=BODY, labels=[], url="u", state="OPEN")
    base.update(kw)
    return Issue(**base)


def project(**kw):
    return Project(name="p", owner="o", repos=["r"], **kw)


class TriageTest(unittest.TestCase):
    def test_go(self):
        self.assertEqual(triage(issue(), project(), [], {}), ("go", ""))

    def test_closed_first(self):
        self.assertEqual(triage(issue(state="CLOSED", title="[Epic] x"), project(), [], {})[0], "skipped")

    def test_prefix_and_label(self):
        self.assertEqual(triage(issue(title="[Epic] big"), project(), [], {})[0], "skipped")
        self.assertEqual(triage(issue(labels=["wontfix"]), project(), [], {}), ("skipped", "label wontfix"))

    def test_estimate(self):
        body = BODY + "\n**Estimate:** 13 SP. **Priority:** P1."
        self.assertEqual(estimate(body), 13)
        self.assertEqual(estimate("Estimate: 5 points"), 5)
        got = triage(issue(body=body), project(max_story_points=8), [], {})
        self.assertEqual(got, ("needs_human", "estimate 13 SP is above the limit 8"))
        self.assertEqual(triage(issue(body=body), project(), [], {})[0], "go")

    def test_dependencies(self):
        body = BODY + "\n- Blocked by o/r#3\nPart of o/r#1\ndepends on #4"
        self.assertEqual(dependency_refs(body), ["o/r#3", "#4"])
        got = triage(issue(body=body), project(), [], {"o/r#3": "OPEN", "#4": "CLOSED"})
        self.assertEqual(got, ("skipped", "blocked by o/r#3"))
        self.assertEqual(triage(issue(body=body), project(), [], {"o/r#3": "CLOSED"})[0], "go")

    def test_open_pr_closes(self):
        prs = [{"number": 9, "headRefName": "feature/x", "body": "Fixes #7"}]
        self.assertEqual(triage(issue(), project(), prs, {}), ("skipped", "PR #9 already closes this issue"))
        prs[0]["body"] += "\n---\n shipped by bishop"
        self.assertEqual(triage(issue(), project(), prs, {})[0], "go")
        prs = [{"number": 9, "headRefName": "f", "body": "Part of #7"}]
        self.assertEqual(triage(issue(), project(), prs, {})[0], "go")

    def test_too_short(self):
        self.assertEqual(triage(issue(body="  short  "), project(), [], {})[0], "needs_human")


if __name__ == "__main__":
    unittest.main()
