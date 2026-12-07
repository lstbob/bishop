import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import guards, pipeline, release
from bishop.config import Project
from bishop.stages import converge, default_graph, gates as gate_stage
from bishop.state import RunState


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def init_repo(tmp):
    subprocess.run(["git", "init", "-b", "main", str(tmp)], check=True, capture_output=True)
    return Path(tmp)


class GraphTests(unittest.TestCase):
    def test_sync_edges(self):
        g = default_graph(Project("p", "o", ["r"]))
        self.assertIn("sync", g.nodes)
        self.assertEqual(g.next_node("ci", "ok"), "sync")
        self.assertEqual(g.next_node("sync", "updated"), "ci")
        self.assertEqual(g.next_node("sync", "ok"), "finish")
        self.assertEqual(g.validate(), [])


class TamperIgnoredTests(unittest.TestCase):
    def test_ignored_untracked_path_is_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            wt = init_repo(d)
            (wt / "a.feature.cs").write_text("x\n")
            (wt / "b.feature.cs").write_text("y\n")
            git(wt, "add", "-A")
            git(wt, "commit", "-m", "tests")
            sha = git(wt, "rev-parse", "HEAD")
            git(wt, "rm", "--cached", "a.feature.cs")
            (wt / ".gitignore").write_text("a.feature.cs\n")
            self.assertEqual(guards.tampered(wt, sha, ["a.feature.cs"]), [])
            (wt / "b.feature.cs").write_text("changed\n")
            self.assertEqual(guards.tampered(wt, sha, ["b.feature.cs"]), ["b.feature.cs"])


class ReviewRepairTests(unittest.TestCase):
    def test_findings_on_locked_tests_go_to_tests_agent(self):
        st = RunState("o", "r", 1)
        st.findings_text = "x"
        st.findings_kind = "review"
        st.reviews = [{"findings": [
            {"file": "tests/A.feature", "title": "t", "fix": "f", "severity": "major"},
            {"file": "src/a.cs", "title": "t2", "fix": "f2", "severity": "major"},
        ]}]
        st.test_files = {"r": ["tests/A.feature"]}
        f = SimpleNamespace(
            cfg=SimpleNamespace(fix_severities=["blocker", "major", "minor"], limits=SimpleNamespace(max_converge_iterations=1)),
            _log=lambda s, m: None,
        )
        ctx = SimpleNamespace(st=st)
        with mock.patch.object(converge.tests_first, "_repair") as repair, \
                mock.patch.object(converge, "loop", return_value="ok"):
            self.assertEqual(converge.run(f, ctx), "ok")
        repair.assert_called_once_with(f, ctx, [{"file": "tests/A.feature", "reason": "t: f"}])


class MergeRetryTests(unittest.TestCase):
    def test_succeeds_after_two_failures(self):
        sleep = mock.Mock()
        with mock.patch.object(release.gh, "pr_merge", side_effect=[RuntimeError("x"), RuntimeError("x"), None]) as merge:
            release.merge_with_retry("o", "r", 1, sleep=sleep)
        self.assertEqual(merge.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_raises_after_attempts(self):
        sleep = mock.Mock()
        with mock.patch.object(release.gh, "pr_merge", side_effect=RuntimeError("x")) as merge:
            with self.assertRaises(RuntimeError):
                release.merge_with_retry("o", "r", 1, sleep=sleep)
        self.assertEqual(merge.call_count, 3)


class LargeFileTests(unittest.TestCase):
    def check(self, d, limit):
        wt = Path(d)
        (wt / "big.bin").write_bytes(b"0" * (6 * 1024 * 1024))
        project = SimpleNamespace(forbidden_added_patterns=[], max_diff_lines=0, max_file_mb=limit)
        ctx = SimpleNamespace(writable=lambda: {"r": wt}, project=project, st=None)
        with mock.patch.object(guards, "gitleaks_hits", return_value=[]):
            return gate_stage.static_pass(SimpleNamespace(_log=lambda st, msg: None), ctx)

    def test_large_file_found(self):
        with tempfile.TemporaryDirectory() as d:
            init_repo(d)
            got = self.check(d, 5.0)
            self.assertIn("large file big.bin", got["tail"])
            self.assertTrue(got["tail"].startswith("Fix these static check findings:"))

    def test_limit_off(self):
        with tempfile.TemporaryDirectory() as d:
            init_repo(d)
            self.assertIsNone(self.check(d, 0))


class RunManyTests(unittest.TestCase):
    def test_same_repo_runs_in_order(self):
        factory = pipeline.Factory(SimpleNamespace(max_parallel=3), log=lambda m: None)
        events, lock = [], threading.Lock()

        def run_issue(owner, repo, number, **kwargs):
            with lock:
                events.append(("start", repo, number))
            time.sleep(0.05)
            with lock:
                events.append(("end", repo, number))
            return RunState(owner, repo, number)

        refs = [("o", "a", 1), ("o", "b", 2), ("o", "a", 3)]
        with mock.patch.object(factory, "run_issue", side_effect=run_issue), \
                mock.patch.object(factory, "refresh_usage"):
            results = factory.run_many(refs)
        self.assertLess(events.index(("end", "a", 1)), events.index(("start", "a", 3)))
        self.assertEqual([(r.owner, r.repo, r.number) for r in results], refs)


if __name__ == "__main__":
    unittest.main()
