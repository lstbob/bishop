import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        self.assertEqual(hits, ["secret: src/a.py", "secret: tests/FooTests.cs"])

    def test_strict_token_is_reported_in_a_test_file(self):
        diff = "+++ b/tests/FooTests.cs\n+var t = \"ghp_" + "a" * 36 + "\";\n"
        self.assertEqual(guards.static_checks(diff, Project("p", "o", ["r"])), ["secret: tests/FooTests.cs"])

    def test_loose_pattern_is_reported_in_a_test_file(self):
        diff = "+++ b/tests/FooTests.cs\n+password = \"hunter2hunter2\"\n"
        self.assertEqual(guards.static_checks(diff, Project("p", "o", ["r"])), ["secret: tests/FooTests.cs"])
        diff = "+++ b/tests/FooTests.cs\n+password = \"fake-password-1\"\n"
        self.assertEqual(guards.static_checks(diff, Project("p", "o", ["r"])), [])
        diff = "+++ b/src/a.py\n+password = \"hunter2hunter2\"\n"
        self.assertEqual(guards.static_checks(diff, Project("p", "o", ["r"])), ["secret: src/a.py"])

    def test_gitleaks_available_follows_which(self):
        with mock.patch.object(guards.shutil, "which", return_value=None):
            self.assertFalse(guards.gitleaks_available())
        with mock.patch.object(guards.shutil, "which", return_value="/bin/gitleaks"):
            self.assertTrue(guards.gitleaks_available())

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


def _git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True,
    ).stdout


class ChangedPathsTest(unittest.TestCase):
    def repo(self, tmp):
        subprocess.run(["git", "init", "-b", "main", tmp], check=True, capture_output=True)
        wt = Path(tmp)
        (wt / "base.txt").write_text("x\n")
        _git(wt, "add", "-A")
        _git(wt, "commit", "-m", "init")
        return wt

    def test_names_with_a_space_or_a_non_ascii_letter_are_exact(self):
        with tempfile.TemporaryDirectory() as tmp:
            wt = self.repo(tmp)
            (wt / "a b.txt").write_text("1\n")
            (wt / "\u00e4.txt").write_text("2\n")
            self.assertEqual(sorted(guards.changed_paths(wt)), sorted(["a b.txt", "\u00e4.txt"]))

    def test_a_staged_rename_returns_only_the_new_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            wt = self.repo(tmp)
            _git(wt, "mv", "base.txt", "moved.txt")
            self.assertEqual(guards.changed_paths(wt), ["moved.txt"])

    def test_a_clean_tree_has_no_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(guards.changed_paths(self.repo(tmp)), [])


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
        self.assertEqual(
            gates.parse_env_lines("x\nBISHOP_ENV BISHOP_PORT=8080\nBISHOP_ENV E2E_A=b=c", ["BISHOP_", "E2E_"]),
            ({"BISHOP_PORT": "8080", "E2E_A": "b=c"}, []),
        )
        self.assertEqual(gates.run_id("Tsqr_UI", 3), "tsqr-ui-3")

    def test_env_lines_keep_only_allowed_prefixes(self):
        out = (
            "BISHOP_ENV TSQR_BASE_URL=http://127.0.0.1:5000\n"
            "BISHOP_ENV PATH=/tmp/evil\n"
            "BISHOP_ENV LD_PRELOAD=/tmp/x.so\n"
            "BISHOP_ENV PATH=/tmp/again\n"
            "TSQR_ADMIN_EMAIL=a@b.c\n"
        )
        self.assertEqual(
            gates.parse_env_lines(out, ["BISHOP_", "E2E_", "TSQR_"]),
            ({"TSQR_BASE_URL": "http://127.0.0.1:5000"}, ["PATH", "LD_PRELOAD"]),
        )
        self.assertEqual(
            gates.parse_env_lines(out, ["BISHOP_", "E2E_"]),
            ({}, ["TSQR_BASE_URL", "PATH", "LD_PRELOAD"]),
        )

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
        self.assertEqual([f["title"] for f in kept], ["t", "missing"])
        self.assertEqual(len(dropped), 3)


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


class SecretScanTest(unittest.TestCase):
    def test_secret_hits_ignores_fake_value(self):
        diff = "+++ b/src/a.py\n+password = \"example-pass-1\"\n"
        self.assertEqual(guards.secret_hits(diff), [])

    def test_size_hits_is_empty_when_max_is_zero(self):
        diff = "+++ b/a.py\n" + "+x\n" * 50
        self.assertEqual(guards.size_hits(diff, 0), [])
        self.assertEqual(len(guards.size_hits(diff, 10)), 1)

    def test_branch_hits_reports_a_secret_in_the_branch(self):
        with tempfile.TemporaryDirectory() as d:
            wt = Path(d)

            def git(*args):
                subprocess.run(["git", "-C", d, *args], check=True, capture_output=True)

            git("init", "-b", "main")
            git("config", "user.email", "t@t")
            git("config", "user.name", "t")
            (wt / "a.txt").write_text("one\n")
            git("add", "-A")
            git("commit", "-m", "init")
            git("update-ref", "refs/remotes/origin/main", "HEAD")
            (wt / "k.txt").write_text("key AKIAABCDEFGHIJKLMNOP\n")
            git("add", "-A")
            git("commit", "-m", "key")
            self.assertEqual(guards.branch_hits(wt, "main", Project("p", "o", ["r"])), ["secret: k.txt"])


if __name__ == "__main__":
    unittest.main()
