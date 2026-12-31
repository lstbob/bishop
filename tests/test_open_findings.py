import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import guards
from bishop.config import Limits
from bishop.graph import Stop
from bishop.stages import review, security, tests_first
from bishop.state import RunState


def finding(severity):
    return {"severity": severity, "file": "a.py", "line": 1, "title": "t", "detail": "d", "fix": "f"}


class OpenFindingsTests(unittest.TestCase):
    NODES = ((review, "review", "review_round"), (security, "security_review", "security_round"))

    def run_node(self, module, findings, st, head="abc", rounds=99):
        calls = []

        def call(*a, **k):
            calls.append(k)
            return SimpleNamespace(data={"verdict": "changes_requested", "summary": "s", "findings": findings})

        st.models = {"review": "m", "security": "m"}
        st.review_round = st.security_round = rounds
        cfg = SimpleNamespace(
            limits=Limits(), fix_severities=["major", "minor"], models=SimpleNamespace(rereview="m"),
        )
        f = SimpleNamespace(cfg=cfg, _log=lambda s, m: None, call=call, values=lambda c: {"base": "main"})
        ctx = SimpleNamespace(st=st, writable=lambda: {"r": Path("/wt")})
        with mock.patch.object(module, "changed_files", return_value={"r": ["a.py"]}), \
                mock.patch.object(review, "scope_text", return_value=""), \
                mock.patch.object(review.gitops, "head_sha", return_value=head):
            return module.run(f, ctx), calls

    def test_a_minor_finding_after_the_last_round_stops_the_run(self):
        for module, node, _ in self.NODES:
            with self.subTest(node):
                st = RunState("o", "r", 1)
                with self.assertRaisesRegex(Stop, "1 finding is still open"):
                    self.run_node(module, [finding("minor")], st)
                self.assertEqual(st.findings_pending, {node: {"r": "abc"}})
                self.assertIn("a.py:1", st.detail)

    def test_a_nit_after_the_last_round_does_not_stop_the_run(self):
        for module, node, _ in self.NODES:
            with self.subTest(node):
                self.assertEqual(self.run_node(module, [finding("nit")], RunState("o", "r", 1))[0], "ok")

    def test_an_earlier_round_sends_the_finding_to_the_fix_agent(self):
        for module, node, _ in self.NODES:
            with self.subTest(node):
                got = self.run_node(module, [finding("minor")], RunState("o", "r", 1), rounds=0)[0]
                self.assertEqual(got, "findings")

    def test_accepted_findings_skip_the_review_of_the_same_commits(self):
        for module, node, _ in self.NODES:
            with self.subTest(node):
                st = RunState("o", "r", 1)
                st.findings_accepted = {node: {"r": "abc"}}
                self.assertEqual(self.run_node(module, [finding("minor")], st), ("ok", []))

    def test_accepted_findings_do_not_cover_other_commits(self):
        for module, node, _ in self.NODES:
            with self.subTest(node):
                st = RunState("o", "r", 1)
                st.findings_accepted = {node: {"r": "abc"}}
                with self.assertRaises(Stop):
                    self.run_node(module, [finding("minor")], st, head="def")


class LockScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.wt = Path(self.tmp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "a@example.test")
        self.git("config", "user.name", "a")
        self.write("src/a.py", "old")
        self.write("tests/test_a.py", "old")
        self.git("add", "-A")
        self.git("commit", "-qm", "base")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.wt), *args], check=True, capture_output=True)

    def write(self, path, text):
        (self.wt / path).parent.mkdir(parents=True, exist_ok=True)
        (self.wt / path).write_text(text)

    def ctx(self, st):
        project = SimpleNamespace(
            test_proof=SimpleNamespace(test_globs=["tests/**"]), test_support_globs=[], spec=SimpleNamespace(dir="specs"),
        )
        return SimpleNamespace(
            st=st, project=project, e2e_repo="", e2e_configured=False, writable=lambda: {"r": self.wt},
            base_for=lambda repo: "main",
        )

    def commit_repair(self, st):
        self.write("src/a.py", "from the implementer")
        self.write("tests/test_a.py", "repaired")
        self.write("specs/a.feature", "Feature: a")
        f = SimpleNamespace(cfg=SimpleNamespace(commit_trailer=""), _log=lambda s, m: None)
        tests_first.commit_tests(f, self.ctx(st), "Repair tests for #1")
        return f

    def test_a_repair_commit_locks_only_the_test_files(self):
        st = RunState("o", "r", 1)
        self.commit_repair(st)
        self.assertEqual(st.test_files["r"], ["specs/a.feature", "tests/test_a.py"])

    def test_a_later_fix_of_a_product_file_is_kept(self):
        st = RunState("o", "r", 1)
        f = self.commit_repair(st)
        st.test_files["r"].append("src/a.py")
        self.write("src/a.py", "fixed")
        self.write("tests/test_a.py", "weakened")
        self.assertEqual(tests_first.tamper_step(f, self.ctx(st), {}), ["r/tests/test_a.py"])
        self.assertEqual((self.wt / "src/a.py").read_text(), "fixed")
        self.assertEqual((self.wt / "tests/test_a.py").read_text(), "repaired")
        self.assertEqual(guards.changed_paths(self.wt), ["src/a.py"])


if __name__ == "__main__":
    unittest.main()
