import hashlib
import unittest
from pathlib import Path

from bishop import gates, guards, prbody, review
from bishop.config import Gate, Project

DIFF_SECRET = """diff --git a/src/a.py b/src/a.py
--- a/src/a.py
+++ b/src/a.py
@@ -1 +1,2 @@
+key = "AKIAABCDEFGHIJKLMNOP"
diff --git a/tests/FooTests.cs b/tests/FooTests.cs
--- a/tests/FooTests.cs
+++ b/tests/FooTests.cs
@@ -1 +1,2 @@
+var k = "AKIAABCDEFGHIJKLMNOP";
"""


class GuardTest(unittest.TestCase):
    def test_non_test_changes(self):
        changed = ["tests/FooTests.cs", "src/A.cs", "specs/7-x/requirements.md", "features/a.feature", "x/BarTests.cs"]
        got = guards.non_test_changes(changed, ["tests/**", "**/*Tests.cs"], ["specs", "features"])
        self.assertEqual(got, ["src/A.cs"])

    def test_secrets_skip_test_files(self):
        project = Project("p", "o", ["r"])
        hits = guards.static_checks(DIFF_SECRET, project)
        self.assertEqual(hits, ["secret: src/a.py"])

    def test_size_and_markers(self):
        project = Project("p", "o", ["r"], max_diff_lines=3)
        diff = "+++ b/a.py\n" + "+x\n" * 2 + "+# TODO later\n+y\n"
        hits = guards.static_checks(diff, project)
        self.assertTrue(any(h.startswith("marker: a.py") for h in hits))
        self.assertTrue(any(h.startswith("size: the diff has 4 changed lines") for h in hits))

    def test_outside_plan(self):
        got = guards.outside_plan(["src/A.cs", "src/B.cs", "tests/T.cs", "specs/1/r.md"], ["src/A.cs"], ["tests/**"], ["specs"])
        self.assertEqual(got, ["src/B.cs"])

    def test_red_detail(self):
        self.assertIn("compile error", guards.red_detail("x error CS0103: nope"))
        self.assertIn("assertion", guards.red_detail("Assert.Equal failed"))


class SignatureTest(unittest.TestCase):
    def test_normalisation(self):
        rd = Path("/runs/a__b__1")
        one = gates.signature("unit", "c", "line 12 at /runs/a__b__1/x.cs:45\nFailed in 3.2s", rd)
        two = gates.signature("unit", "c", "line 99 at /runs/a__b__1/x.cs:7\nFailed in 8.1s", rd)
        three = gates.signature("unit", "c", "other failure", rd)
        self.assertEqual(one, two)
        self.assertNotEqual(one, three)
        self.assertEqual(len(one), len(hashlib.sha1(b"").hexdigest()))

    def test_env_lines_and_run_id(self):
        self.assertEqual(gates.parse_env_lines("x\nBISHOP_ENV PORT=8080\nBISHOP_ENV A=b=c"), {"PORT": "8080", "A": "b=c"})
        self.assertEqual(gates.run_id("Tsqr_UI", 3), "tsqr-ui-3")

    def test_gate_applies(self):
        api = Gate("e2e-api", ["x"], when="api")
        ui = Gate("e2e-ui", ["x"], when="ui")
        code = Gate("c", ["x"], when="code")
        self.assertTrue(gates.gate_applies(api, {"api"}, False, "none", [], "specs"))
        self.assertTrue(gates.gate_applies(api, set(), True, "none", [], "specs"))
        self.assertFalse(gates.gate_applies(api, {"unit"}, False, "none", [], "specs"))
        self.assertTrue(gates.gate_applies(ui, set(), False, "changed", [], "specs"))
        self.assertFalse(gates.gate_applies(ui, {"api"}, False, "none", [], "specs"))
        self.assertFalse(gates.gate_applies(code, set(), False, "none", ["specs/1/a.md", "README.md"], "specs"))
        self.assertTrue(gates.gate_applies(code, set(), False, "none", ["src/a.py"], "specs"))


class FilterTest(unittest.TestCase):
    def test_filter(self):
        findings = [
            {"severity": "major", "file": "./src/A.cs", "line": 1, "title": "t", "detail": "d", "fix": "f"},
            {"severity": "minor", "file": "other/B.cs", "line": 1, "title": "t", "detail": "d", "fix": "f"},
            {"severity": "blocker", "file": "", "line": 0, "title": "missing", "detail": "d", "fix": "f"},
            {"severity": "minor", "file": "", "line": 0, "title": "vague", "detail": "d", "fix": "f"},
            {"severity": "minor", "file": "A.cs", "line": 1, "title": "suffix", "detail": "d", "fix": "f"},
        ]
        kept, dropped = review.filter_findings(findings, {"r": ["src/A.cs"], "e": ["x.feature"]})
        self.assertEqual([f["title"] for f in kept], ["t", "missing", "suffix"])
        self.assertEqual(len(dropped), 2)


class PrBodyTest(unittest.TestCase):
    entries = [
        {"gate": "unit", "cmd": "c", "code": 0, "tail": "", "seconds": 4},
        {"gate": "e2e-api", "status": "skipped", "reason": "the spec has no api scenario"},
        {"gate": "red check", "status": "pass", "detail": "unit tests fail before the change (assertion)", "seconds": 3},
    ]
    features = [{"path": "a/x.feature", "content": "Feature: F\n  @REQ-1 @unit\n  Scenario: S\n    When a\n    Then b\n"}]
    reqs = [{"id": "REQ-1", "text": "The API shall a.", "pattern": "ubiquitous"}]

    def test_level_results(self):
        self.assertEqual(prbody.level_results(self.entries), {"unit": "pass", "api": "skipped", "ui": "skipped"})

    def test_issue_body(self):
        body = prbody.render_issue_pr_body(
            impl_body="Summary", number=7, reqs=self.reqs, features=self.features, entries=self.entries,
            outside=["src/B.cs"], companion="o/e2e#9", e2e_configured=False, footer="foot",
        )
        for needle in ("Closes #7", "Companion PR: o/e2e#9", "## Requirements (EARS)", "- REQ-1 (ubiquitous)",
                       "| REQ-1 | S | unit | unit: pass |", "## Gates", "| red check | pass: unit tests fail",
                       "e2e not configured", "## Files outside the plan", "- `src/B.cs`", "---\nfoot"):
            self.assertIn(needle, body)

    def test_e2e_body(self):
        body = prbody.render_e2e_pr_body(owner="o", repo="r", number=7, features=self.features, companion="o/r#8", footer="foot")
        self.assertIn("Part of o/r#7", body)
        self.assertIn("Companion PR: o/r#8", body)
        self.assertIn("- `a/x.feature`", body)


if __name__ == "__main__":
    unittest.main()
