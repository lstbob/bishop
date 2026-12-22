import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import release
from bishop.config import Limits
from bishop.stages import finish
from bishop.state import RunState


def fake_run(count, tags, ancestor_rc, calls):
    def run(cmd, **kwargs):
        calls.append(cmd)
        sub = cmd[3]
        out, rc = "", 0
        if sub == "rev-list":
            out = count
        elif sub == "tag" and cmd[4] == "-l":
            out = tags
        elif sub == "merge-base":
            rc = ancestor_rc
        return SimpleNamespace(stdout=out, returncode=rc)
    return run


class NextVersionTests(unittest.TestCase):
    def test_none(self):
        self.assertEqual(release.next_version([]), "0.1.0")

    def test_ignores_non_release_tags(self):
        self.assertEqual(release.next_version(["v0.4.0", "v0.3.9", "v1.2.3-rc1", "junk"]), "0.4.1")

    def test_numeric_order(self):
        self.assertEqual(release.next_version(["v1.10.0", "v1.9.9"]), "1.10.1")


class ReleaseTests(unittest.TestCase):
    def test_nothing_to_release(self):
        calls = []
        with mock.patch("bishop.release.shell.run", fake_run("0\n", "", 0, calls)), \
                mock.patch("bishop.release.gh.create_pr") as create:
            got = release.release("o", "r", Path("/m"), "develop", "main")
        self.assertEqual(got, "")
        create.assert_not_called()

    def test_full_release(self):
        calls = []
        with mock.patch("bishop.release.shell.run", fake_run("3\n", "v0.1.0\n", 1, calls)), \
                mock.patch("bishop.release.gh.find_pr", return_value=None), \
                mock.patch("bishop.release.gh.required_checks", return_value=frozenset()), \
                mock.patch("bishop.release.gh.create_pr", side_effect=[11, 12]) as create, \
                mock.patch("bishop.release.wait_for_checks", return_value="pass"), \
                mock.patch("bishop.release.gh.pr_merge") as merge:
            got = release.release("o", "r", Path("/m"), "develop", "main")
        self.assertEqual(got, "0.1.1")
        self.assertEqual(create.call_count, 2)
        self.assertEqual(create.call_args_list[0].args[2:4], ("release/0.1.1", "main"))
        self.assertEqual(create.call_args_list[1].args[2:4], ("main", "develop"))
        self.assertEqual(merge.call_args_list, [
            mock.call("o", "r", 11, delete_branch=True),
            mock.call("o", "r", 12, delete_branch=False),
        ])
        self.assertIn(["git", "-C", "/m", "push", "origin", "v0.1.1"], calls)

    def test_reuses_open_release_pr_and_waits_for_required_checks(self):
        calls = []
        with mock.patch("bishop.release.shell.run", fake_run("3\n", "v0.1.0\n", 0, calls)), \
                mock.patch("bishop.release.gh.find_pr", return_value=9), \
                mock.patch("bishop.release.gh.required_checks", return_value=frozenset({"compose"})), \
                mock.patch("bishop.release.gh.create_pr") as create, \
                mock.patch("bishop.release.wait_for_checks", return_value="pass") as wait, \
                mock.patch("bishop.release.gh.pr_merge") as merge:
            release.release("o", "r", Path("/m"), "develop", "main")
        create.assert_not_called()
        self.assertEqual(wait.call_args.args[2], 9)
        self.assertEqual(wait.call_args.args[-1], frozenset({"compose"}))
        merge.assert_called_once_with("o", "r", 9, delete_branch=True)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def time(self):
        return self.now

    def sleep(self, sec):
        self.now += sec


def wait_with(summaries):
    clock = FakeClock()
    with mock.patch("bishop.release.gh.pr_checks"), \
            mock.patch("bishop.release.gh.checks_summary", side_effect=summaries):
        return release.wait_for_checks("o", "r", 7, 100, 10, 30, clock.sleep, clock.time)


def wait_with_checks(rounds, required):
    clock = FakeClock()
    with mock.patch("bishop.release.gh.pr_checks", side_effect=rounds):
        return release.wait_for_checks("o", "r", 7, 100, 10, 30, clock.sleep, clock.time, required)


def check(name, bucket):
    return {"name": name, "bucket": bucket}


class WaitForChecksTests(unittest.TestCase):
    def test_pending_then_pass(self):
        self.assertEqual(wait_with(["pending", "pending", "pass"]), "pass")

    def test_pending_then_fail(self):
        self.assertEqual(wait_with(["pending", "fail"]), "fail")

    def test_none_after_grace(self):
        self.assertEqual(wait_with(["none"] * 20), "none")

    def test_timeout(self):
        self.assertEqual(wait_with(["pending"] * 50), "timeout")

    def test_waits_for_a_required_check_that_is_not_reported(self):
        early = [check("analyze", "pass")]
        later = early + [check("compose", "pass")]
        self.assertEqual(wait_with_checks([early, early, later], frozenset({"compose"})), "pass")

    def test_required_check_that_never_reports_times_out(self):
        rounds = [[check("analyze", "pass")]] * 50
        self.assertEqual(wait_with_checks(rounds, frozenset({"compose"})), "timeout")

    def test_no_checks_with_required_checks_is_not_none(self):
        self.assertEqual(wait_with_checks([[]] * 50, frozenset({"compose"})), "timeout")

    def test_failed_required_check_fails(self):
        rounds = [[check("analyze", "pass"), check("compose", "fail")]]
        self.assertEqual(wait_with_checks(rounds, frozenset({"compose"})), "fail")


class ReleaseChecksTests(unittest.TestCase):
    def run_release(self, result, **kw):
        calls = []
        with mock.patch("bishop.release.shell.run", fake_run("3\n", "v0.1.0\n", 0, calls)), \
                mock.patch("bishop.release.gh.find_pr", return_value=None), \
                mock.patch("bishop.release.gh.required_checks", return_value=frozenset()), \
                mock.patch("bishop.release.gh.create_pr", return_value=7), \
                mock.patch("bishop.release.wait_for_checks", return_value=result), \
                mock.patch("bishop.release.gh.pr_merge") as merge:
            try:
                release.release("o", "r", Path("/m"), "develop", "main", **kw)
            finally:
                self.merge = merge

    def test_failed_checks_block_merge(self):
        with self.assertRaises(release.ReleaseBlocked):
            self.run_release("fail")
        self.merge.assert_not_called()

    def test_timeout_blocks_merge(self):
        with self.assertRaises(release.ReleaseBlocked):
            self.run_release("timeout")
        self.merge.assert_not_called()

    def test_no_checks_block_merge_by_default(self):
        with self.assertRaises(release.ReleaseBlocked) as caught:
            self.run_release("none")
        self.assertIn("has no checks", str(caught.exception))
        self.merge.assert_not_called()

    def test_no_checks_merge_when_allowed(self):
        self.run_release("none", allow_no_checks=True)
        self.merge.assert_called_once_with("o", "r", 7, delete_branch=True)

    def test_passing_checks_merge(self):
        self.run_release("pass")
        self.merge.assert_called_once_with("o", "r", 7, delete_branch=True)


class FinishTests(unittest.TestCase):
    def build(self, tmp, auto_merge, auto_release):
        st = RunState("o", "r", 7)
        st.prs = {"r": 5}
        st.models = {k: "m" for k in ("plan", "tests", "implement", "review", "fix")}
        project = SimpleNamespace(
            branching="gitflow", develop_branch="develop", default_branch="main", review_paths=[],
            no_checks_repos=[], version_files=[],
        )
        ctx = SimpleNamespace(st=st, project=project, rd=Path(tmp), writable=lambda: {})
        cfg = SimpleNamespace(
            auto_merge=auto_merge, auto_release=auto_release, workdir=Path(tmp), limits=Limits()
        )
        f = SimpleNamespace(cfg=cfg, _log=lambda s, m: None)
        return st, f, ctx

    def test_auto_merge_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            st, f, ctx = self.build(tmp, True, True)
            with mock.patch.object(finish, "gh") as gh, \
                    mock.patch.object(finish.release, "release", return_value="0.2.0"), \
                    mock.patch.object(release.gitops, "ensure_mirror", return_value=Path(tmp)), \
                    mock.patch.object(finish.state, "save"):
                self.assertEqual(finish.run(f, ctx), "ok")
        gh.pr_ready.assert_called_once_with("o", "r", 5)
        gh.pr_merge.assert_called_once_with("o", "r", 5)
        gh.close_issue.assert_called_once()
        self.assertIn("released them", gh.close_issue.call_args.args[3])
        self.assertIn("- [r#5](https://github.com/o/r/pull/5)", gh.close_issue.call_args.args[3])
        gh.comment.assert_not_called()
        self.assertEqual(st.stage, "done")

    def test_human_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            st, f, ctx = self.build(tmp, False, False)
            with mock.patch.object(finish, "gh") as gh, \
                    mock.patch.object(finish.state, "save"):
                finish.run(f, ctx)
        gh.pr_merge.assert_not_called()
        gh.close_issue.assert_not_called()
        self.assertIn("A human merges the PRs.", gh.comment.call_args.args[3])
        self.assertEqual(st.stage, "done")

    def test_held_files_stop_merge(self):
        held = ["r/.github/workflows/ci.yml"]
        with tempfile.TemporaryDirectory() as tmp:
            st, f, ctx = self.build(tmp, True, True)
            ctx.project.review_paths = [".github/**"]
            with mock.patch.object(finish, "gh") as gh, \
                    mock.patch.object(finish.mergegate, "merge_held", return_value=held), \
                    mock.patch.object(finish.release, "release") as rel, \
                    mock.patch.object(finish.state, "save"):
                finish.run(f, ctx)
        gh.pr_merge.assert_not_called()
        gh.close_issue.assert_not_called()
        rel.assert_not_called()
        self.assertIn("review_paths", gh.comment.call_args.args[3])
        self.assertIn("`r/.github/workflows/ci.yml`", gh.comment.call_args.args[3])
        gh.edit_labels.assert_any_call("o", "r", 5, ["bishop:ready"], [])

    def test_held_files_send_review_needed(self):
        held = ["r/.github/workflows/ci.yml"]
        with tempfile.TemporaryDirectory() as tmp:
            st, f, ctx = self.build(tmp, True, True)
            f.notify_run = mock.Mock()
            with mock.patch.object(finish, "gh"), \
                    mock.patch.object(finish.mergegate, "merge_held", return_value=held), \
                    mock.patch.object(finish.state, "save"):
                finish.run(f, ctx)
        f.notify_run.assert_called_once_with(
            ctx, "review_needed", "review_needed",
            "the PR changes files that need a review by a person: r/.github/workflows/ci.yml",
        )
        self.assertTrue(st.awaiting_merge)
        self.assertEqual(st.held_files, held)

    def test_auto_merge_off_sends_review_needed(self):
        with tempfile.TemporaryDirectory() as tmp:
            st, f, ctx = self.build(tmp, False, False)
            f.notify_run = mock.Mock()
            with mock.patch.object(finish, "gh"), mock.patch.object(finish.state, "save"):
                finish.run(f, ctx)
        f.notify_run.assert_called_once_with(
            ctx, "review_needed", "review_needed", "auto_merge is off; a person merges the PR"
        )
        self.assertTrue(st.awaiting_merge)
        self.assertEqual(st.held_files, [])

    def test_merge_sends_done(self):
        with tempfile.TemporaryDirectory() as tmp:
            st, f, ctx = self.build(tmp, True, True)
            f.notify_run = mock.Mock()
            with mock.patch.object(finish, "gh"), \
                    mock.patch.object(finish.release, "release", return_value="0.2.0"), \
                    mock.patch.object(release.gitops, "ensure_mirror", return_value=Path(tmp)), \
                    mock.patch.object(finish.state, "save"):
                finish.run(f, ctx)
        f.notify_run.assert_called_once_with(
            ctx, "done", "done", "bishop merged the PRs and released r v0.2.0"
        )
        self.assertFalse(st.awaiting_merge)

    def test_notify_error_does_not_fail_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            st, f, ctx = self.build(tmp, False, False)
            f.notify_run = mock.Mock(side_effect=RuntimeError("boom"))
            with mock.patch.object(finish, "gh"), mock.patch.object(finish.state, "save"):
                self.assertEqual(finish.run(f, ctx), "ok")
        self.assertEqual(st.stage, "done")


if __name__ == "__main__":
    unittest.main()
