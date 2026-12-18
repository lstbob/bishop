import unittest
from types import SimpleNamespace
from unittest import mock

from bishop.config import Project
from bishop import gh
from bishop.gh import Issue
from bishop.stages import triage as stage
from bishop.state import RunState
from bishop.triage import dependency_refs, estimate, triage

BODY = "x" * 60
TRUSTED = {"u"}
TRUSTED_PR = {"author": {"login": "u"}, "isDraft": False, "isCrossRepository": False, "mergeable": "MERGEABLE"}


def issue(**kw):
    base = dict(owner="o", repo="r", number=7, title="Fix it", body=BODY, labels=[], url="u", state="OPEN")
    base.update(kw)
    return Issue(**base)


def project(**kw):
    return Project(name="p", owner="o", repos=["r"], **kw)


class TriageTest(unittest.TestCase):
    def test_go(self):
        self.assertEqual(triage(issue(), project(), [], {}, trusted=TRUSTED), ("go", ""))

    def test_closed_first(self):
        self.assertEqual(triage(issue(state="CLOSED", title="[Epic] x"), project(), [], {}, trusted=TRUSTED)[0], "skipped")

    def test_prefix_and_label(self):
        self.assertEqual(triage(issue(title="[Epic] big"), project(), [], {}, trusted=TRUSTED)[0], "skipped")
        self.assertEqual(triage(issue(labels=["wontfix"]), project(), [], {}, trusted=TRUSTED), ("skipped", "label wontfix"))

    def test_estimate(self):
        body = BODY + "\n**Estimate:** 13 SP. **Priority:** P1."
        self.assertEqual(estimate(body), 13)
        self.assertEqual(estimate("Estimate: 5 points"), 5)
        got = triage(issue(body=body), project(max_story_points=8), [], {}, trusted=TRUSTED)
        self.assertEqual(got, ("needs_human", "estimate 13 SP is above the limit 8"))
        self.assertEqual(triage(issue(body=body), project(), [], {}, trusted=TRUSTED)[0], "go")

    def test_dependencies(self):
        body = BODY + "\n- Blocked by o/r#3\nPart of o/r#1\ndepends on #4"
        self.assertEqual(dependency_refs(body), ["o/r#3", "#4"])
        got = triage(issue(body=body), project(), [], {"o/r#3": "OPEN", "#4": "CLOSED"}, trusted=TRUSTED)
        self.assertEqual(got, ("skipped", "blocked by o/r#3"))
        self.assertEqual(triage(issue(body=body), project(), [], {"o/r#3": "CLOSED"}, trusted=TRUSTED)[0], "go")

    def test_open_pr_closes(self):
        prs = [{"number": 9, "headRefName": "feature/x", "body": "Fixes #7", **TRUSTED_PR}]
        self.assertEqual(triage(issue(), project(), prs, {}, trusted=TRUSTED), ("skipped", "PR #9 already closes this issue"))
        prs[0]["body"] += "\n---\n shipped by bishop"
        self.assertEqual(triage(issue(), project(), prs, {}, trusted=TRUSTED)[0], "go")
        prs = [{"number": 9, "headRefName": "f", "body": "Part of #7"}]
        self.assertEqual(triage(issue(), project(), prs, {}, trusted=TRUSTED)[0], "go")

    def test_too_short(self):
        self.assertEqual(triage(issue(body="  short  "), project(), [], {}, trusted=TRUSTED)[0], "needs_human")


def pr_with(**kw):
    return [{"number": 9, "headRefName": "feature/x", "body": "Fixes #7", **TRUSTED_PR, **kw}]


class TrustedPrTests(unittest.TestCase):
    def verdict(self, prs):
        return triage(issue(), project(), prs, {}, trusted=TRUSTED)[0]

    def test_trusted_pr_skips(self):
        self.assertEqual(self.verdict(pr_with()), "skipped")

    def test_untrusted_author_goes(self):
        self.assertEqual(self.verdict(pr_with(author={"login": "mallory"})), "go")

    def test_missing_author_goes(self):
        prs = pr_with()
        del prs[0]["author"]
        self.assertEqual(self.verdict(prs), "go")

    def test_fork_goes(self):
        self.assertEqual(self.verdict(pr_with(isCrossRepository=True)), "go")

    def test_draft_goes(self):
        self.assertEqual(self.verdict(pr_with(isDraft=True)), "go")

    def test_conflict_goes_and_unknown_skips(self):
        self.assertEqual(self.verdict(pr_with(mergeable="CONFLICTING")), "go")
        self.assertEqual(self.verdict(pr_with(mergeable="UNKNOWN")), "skipped")

    def test_shipped_marker_goes(self):
        self.assertEqual(self.verdict(pr_with(body="Fixes #7\n---\nshipped by bishop")), "go")


class StageTrustTests(unittest.TestCase):
    def test_run_passes_trusted_authors(self):
        st = RunState("o", "r", 7)
        ctx = SimpleNamespace(st=st, issue=issue(), project=project())
        f = SimpleNamespace(trusted_authors=lambda owner: {owner})
        prs = pr_with(author={"login": "mallory"})
        with mock.patch.object(stage.gh, "open_prs", return_value=prs):
            self.assertEqual(stage.run(f, ctx), "ok")

    def test_open_prs_requests_trust_fields(self):
        with mock.patch.object(gh, "_gh", return_value="[]") as call:
            gh.open_prs("o", "r")
        fields = call.call_args[0][0][call.call_args[0][0].index("--json") + 1]
        for name in ("author", "isDraft", "isCrossRepository", "mergeable"):
            self.assertIn(name, fields)


if __name__ == "__main__":
    unittest.main()
