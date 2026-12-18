import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import followup, notify, state
from bishop.config import Limits, Notify
from bishop import release
from bishop.release import ReleaseBlocked
from bishop.state import RunState


def make_factory(workdir, auto_release=True):
    project = SimpleNamespace(branching="gitflow", develop_branch="develop", default_branch="main", no_checks_repos=[], version_files=[])
    cfg = SimpleNamespace(
        workdir=Path(workdir), auto_release=auto_release, limits=Limits(), notify=Notify(), trigger_label="bishop",
        project_for=lambda owner, repo: project,
    )
    logs = []
    factory = SimpleNamespace(
        cfg=cfg, _log_plain=logs.append, now=lambda: datetime(2026, 11, 30, 12, 0).astimezone()
    )
    return factory, logs


def save_run(workdir, number, awaiting=True, prs=None):
    st = RunState("o", "r", number, stage="done")
    st.prs = prs or {"r": number + 100}
    st.awaiting_merge = awaiting
    st.held_files = ["r/.github/workflows/ci.yml"]
    state.save(st, state.run_dir(Path(workdir), "o", "r", number))
    return st


def load_run(workdir, number):
    return state.load(state.run_dir(Path(workdir), "o", "r", number))


class CheckAwaitingTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(followup.siblings, "gh")
        self.siblings_gh = patcher.start()
        self.addCleanup(patcher.stop)

    def patched(self):
        return (
            mock.patch.object(followup, "gh"),
            mock.patch.object(followup.release, "release"),
            mock.patch.object(release.gitops, "ensure_mirror", return_value=Path("/m")),
            mock.patch.object(followup.notify, "send"),
        )

    def test_all_merged_releases_and_closes(self):
        with tempfile.TemporaryDirectory() as d:
            f, _ = make_factory(d)
            save_run(d, 7)
            p_gh, p_rel, p_mirror, p_send = self.patched()
            with p_gh as gh, p_rel as rel, p_mirror, p_send as send:
                gh.pr_state.return_value = "MERGED"
                rel.return_value = "0.2.0"
                followup.check_awaiting(f)
            rel.assert_called_once_with(
                "o", "r", Path("/m"), "develop", "main",
                timeout_sec=f.cfg.limits.ci_timeout_sec,
                poll_sec=f.cfg.limits.ci_poll_sec,
                grace_sec=f.cfg.limits.ci_appear_grace_sec,
                allow_no_checks=False,
                version_files=[],
            )
            gh.close_issue.assert_called_once()
            self.assertEqual(gh.close_issue.call_args.args[:3], ("o", "r", 7))
            self.assertEqual(
                gh.close_issue.call_args.args[3],
                "A person merged the PRs: [r#107](https://github.com/o/r/pull/107). bishop released them: r v0.2.0.",
            )
            gh.edit_labels.assert_any_call("o", "r", 107, ["bishop:merged"], ["bishop:ready"])
            gh.edit_labels.assert_any_call("o", "r", 7, ["bishop:merged"], ["bishop:ready"])
            self.assertEqual(send.call_args.args[1], "done")
            st = load_run(d, 7)
            self.assertFalse(st.awaiting_merge)
            self.assertEqual(st.held_files, [])

    def test_merged_without_auto_release_closes_without_release(self):
        with tempfile.TemporaryDirectory() as d:
            f, _ = make_factory(d, auto_release=False)
            save_run(d, 7)
            p_gh, p_rel, p_mirror, p_send = self.patched()
            with p_gh as gh, p_rel as rel, p_mirror, p_send:
                gh.pr_state.return_value = "MERGED"
                followup.check_awaiting(f)
            rel.assert_not_called()
            self.assertIn("bishop found nothing to release.", gh.close_issue.call_args.args[3])
            self.assertFalse(load_run(d, 7).awaiting_merge)

    def test_closed_pr_ends_the_run(self):
        with tempfile.TemporaryDirectory() as d:
            f, _ = make_factory(d)
            save_run(d, 7, prs={"r": 107, "s": 108})
            p_gh, p_rel, p_mirror, p_send = self.patched()
            with p_gh as gh, p_rel as rel, p_mirror, p_send:
                gh.pr_state.side_effect = lambda owner, repo, pr: "CLOSED" if repo == "s" else "MERGED"
                followup.check_awaiting(f)
            gh.comment.assert_called_once_with(
                "o", "r", 7,
                "bishop: a PR of this run was closed without a merge. The run ends here.\n\n"
                "**PR:** [r#107](https://github.com/o/r/pull/107) · [s#108](https://github.com/o/s/pull/108)",
            )
            gh.edit_labels.assert_called_once_with("o", "r", 7, [], ["bishop:ready"])
            rel.assert_not_called()
            gh.close_issue.assert_not_called()
            self.assertFalse(load_run(d, 7).awaiting_merge)

    def test_open_pr_does_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            f, _ = make_factory(d)
            save_run(d, 7, prs={"r": 107, "s": 108})
            p_gh, p_rel, p_mirror, p_send = self.patched()
            with p_gh as gh, p_rel as rel, p_mirror, p_send as send:
                gh.pr_state.side_effect = lambda owner, repo, pr: "OPEN" if repo == "s" else "MERGED"
                followup.check_awaiting(f)
            rel.assert_not_called()
            send.assert_not_called()
            gh.comment.assert_not_called()
            gh.close_issue.assert_not_called()
            gh.edit_labels.assert_not_called()
            self.assertTrue(load_run(d, 7).awaiting_merge)

    def test_blocked_release_alerts_and_stops_the_wait(self):
        with tempfile.TemporaryDirectory() as d:
            f, _ = make_factory(d)
            save_run(d, 7)
            p_gh, p_rel, p_mirror, p_send = self.patched()
            with p_gh as gh, p_rel as rel, p_mirror, p_send as send:
                gh.pr_state.return_value = "MERGED"
                rel.side_effect = ReleaseBlocked("the checks of release PR #9 did not pass (fail)")
                followup.check_awaiting(f)
            gh.comment.assert_called_once()
            self.assertTrue(gh.comment.call_args.args[3].startswith("**bishop could not release:** the checks"))
            self.assertIn("**PR:** [r#107](https://github.com/o/r/pull/107)", gh.comment.call_args.args[3])
            gh.close_issue.assert_not_called()
            send.assert_called_once()
            self.assertEqual(send.call_args.args[1], "failed")
            self.assertEqual(send.call_args.args[2], "bishop: o/r#7 release failed after merge")
            self.assertIn("**Next step:** Release develop into main by hand.", send.call_args.args[3])
            self.assertFalse(load_run(d, 7).awaiting_merge)

    def test_pr_state_error_does_not_stop_the_next_run(self):
        with tempfile.TemporaryDirectory() as d:
            f, logs = make_factory(d)
            save_run(d, 7, prs={"other": 107})
            save_run(d, 8)
            p_gh, p_rel, p_mirror, p_send = self.patched()

            def pr_state(owner, repo, pr):
                if pr == 107:
                    raise RuntimeError("gh is down")
                return "MERGED"

            with p_gh as gh, p_rel as rel, p_mirror, p_send:
                gh.pr_state.side_effect = pr_state
                rel.return_value = ""
                followup.check_awaiting(f)
            self.assertTrue(any("o/r#7" in line and "gh is down" in line for line in logs))
            self.assertTrue(load_run(d, 7).awaiting_merge)
            self.assertFalse(load_run(d, 8).awaiting_merge)
            self.assertEqual(gh.close_issue.call_args.args[:3], ("o", "r", 8))

    def test_a_merge_sends_a_waiting_run_of_the_same_repo_back_to_sync(self):
        with tempfile.TemporaryDirectory() as d:
            f, _ = make_factory(d)
            save_run(d, 7)
            save_run(d, 8)
            p_gh, p_rel, p_mirror, p_send = self.patched()
            with p_gh as gh, p_rel as rel, p_mirror, p_send:
                gh.pr_state.side_effect = lambda owner, repo, pr: "MERGED" if pr == 108 else "OPEN"
                rel.return_value = ""
                followup.check_awaiting(f)
            waiting = load_run(d, 7)
            self.assertFalse(waiting.awaiting_merge)
            self.assertEqual((waiting.stage, waiting.node), ("ci_passed", "sync"))
            self.assertEqual(waiting.history[-1]["note"], "the base branch moved: o/r#8 was merged")
            self.siblings_gh.edit_labels.assert_called_once_with("o", "r", 7, ["bishop"], ["bishop:ready"])

    def test_runs_that_do_not_wait_are_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            f, _ = make_factory(d)
            save_run(d, 7, awaiting=False)
            p_gh, p_rel, p_mirror, p_send = self.patched()
            with p_gh as gh, p_rel, p_mirror, p_send:
                followup.check_awaiting(f)
            gh.pr_state.assert_not_called()


class NextStepTests(unittest.TestCase):
    def test_review_needed_and_done(self):
        self.assertEqual(
            notify.next_step("review_needed", "o/r#1"),
            "Review and merge the PR. bishop then releases it and closes the issue.",
        )
        self.assertEqual(notify.next_step("done", "o/r#1"), "Nothing to do.")


if __name__ == "__main__":
    unittest.main()
