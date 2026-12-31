import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gh, state, usage
from bishop.config import Improve, Limits, Notify
from bishop.pipeline import Factory
from bishop.state import RunState


def make_factory(workdir, executor):
    project = SimpleNamespace(owner="o", repos=["r"])
    cfg = SimpleNamespace(
        workdir=Path(workdir), max_parallel=2, trigger_label="bishop", executor=executor,
        max_cost_usd_per_day=150.0, max_consecutive_failures=3, trusted_labelers=[],
        limits=Limits(), notify=Notify(), improve=Improve(), projects=[project],
        project_for=lambda owner, repo: project,
    )
    cfg.agent = SimpleNamespace(claude_bin="claude")
    return Factory(cfg, log=lambda msg: None)


def make_run(workdir, number, stages):
    rd = state.run_dir(Path(workdir), "o", "r", number)
    st = RunState("o", "r", number)
    for stage in stages:
        st.advance(stage)
    state.save(st, rd)
    return rd


def labeled(data):
    def list_labeled(owner, repo, label):
        return [(number, "t") for number, labels in data.items() if label in labels]
    return list_labeled


class RetryLabelTests(unittest.TestCase):
    def run_retry(self, d, executor, data, labeler="o"):
        f = make_factory(d, executor)
        with mock.patch.object(gh, "list_labeled", side_effect=labeled(data)), \
                mock.patch.object(gh, "issue_trust_facts", return_value=gh.TrustFacts("o", set(), labeler)), \
                mock.patch.object(gh, "edit_labels") as edit, mock.patch.object(gh, "comment") as comment:
            f._retry_by_label()
        return edit, comment

    def run_approve(self, d, executor, data, labeler="o"):
        usage.pause(Path(d), datetime.now().astimezone())
        f = make_factory(d, executor)
        with mock.patch.object(gh, "list_labeled", side_effect=labeled(data)), \
                mock.patch.object(gh, "issue_trust_facts", return_value=gh.TrustFacts("o", set(), labeler)), \
                mock.patch.object(gh, "edit_labels") as edit, mock.patch.object(gh, "comment") as comment:
            result = f._approve_by_label()
        return result, edit, comment

    def test_retry_label_resumes_failed_run(self):
        with tempfile.TemporaryDirectory() as d:
            rd = make_run(d, 7, ["triaged", "failed"])
            edit, comment = self.run_retry(d, "any", {7: ["bishop:retry"]})
            self.assertEqual(state.load(rd).stage, "triaged")
            edit.assert_any_call("o", "r", 7, ["bishop"], ["bishop:needs-human", "bishop:failed", "bishop:paused"])
            edit.assert_any_call("o", "r", 7, [], ["bishop:retry"])
            for call in comment.call_args_list:
                self.assertFalse(call.args[3].startswith("**bishop did not retry"))

    def held_run(self, d):
        rd = make_run(d, 7, ["triaged", "needs_human"])
        st = state.load(rd)
        st.push_pending = {"r": "digest"}
        state.save(st, rd)
        return rd

    def test_push_approval_alone_approves_the_held_push(self):
        with tempfile.TemporaryDirectory() as d:
            rd = self.held_run(d)
            edit, _ = self.run_retry(d, "any", {7: ["bishop:push-approved"]})
            self.assertEqual(state.load(rd).push_approved, {"r": "digest"})
            edit.assert_any_call("o", "r", 7, [], ["bishop:push-approved"])

    def test_retry_alone_does_not_approve_the_held_push(self):
        with tempfile.TemporaryDirectory() as d:
            rd = self.held_run(d)
            self.run_retry(d, "any", {7: ["bishop:retry"]})
            self.assertEqual(state.load(rd).push_approved, {})

    def test_retry_with_a_push_approval_keeps_the_approval(self):
        with tempfile.TemporaryDirectory() as d:
            rd = self.held_run(d)
            edit, comment = self.run_retry(d, "any", {7: ["bishop:retry", "bishop:push-approved"]})
            self.assertEqual(state.load(rd).stage, "triaged")
            self.assertEqual(state.load(rd).push_approved, {"r": "digest"})
            edit.assert_any_call("o", "r", 7, [], ["bishop:push-approved", "bishop:retry"])
            comment.assert_called_once()
            self.assertIn("a person approved the push", comment.call_args.args[3])

    def test_untrusted_push_approval_with_a_trusted_retry_does_not_approve(self):
        with tempfile.TemporaryDirectory() as d:
            rd = self.held_run(d)
            f = make_factory(d, "any")
            data = {7: ["bishop:retry", "bishop:push-approved"]}
            with mock.patch.object(gh, "list_labeled", side_effect=labeled(data)), \
                    mock.patch.object(f, "_label_trusted", side_effect=lambda ref, label: label == "bishop:retry"), \
                    mock.patch.object(gh, "edit_labels"), mock.patch.object(gh, "comment"):
                f._retry_by_label()
            self.assertEqual(state.load(rd).stage, "triaged")
            self.assertEqual(state.load(rd).push_approved, {})

    def open_findings_run(self, d):
        rd = make_run(d, 7, ["triaged", "needs_human"])
        st = state.load(rd)
        st.node = "review"
        st.findings_pending = {"review": {"r": "sha"}}
        state.save(st, rd)
        return rd

    def test_accepting_the_findings_resumes_the_run(self):
        with tempfile.TemporaryDirectory() as d:
            rd = self.open_findings_run(d)
            edit, comment = self.run_retry(d, "any", {7: ["bishop:findings-accepted"]})
            st = state.load(rd)
            self.assertEqual((st.stage, st.findings_accepted), ("triaged", {"review": {"r": "sha"}}))
            edit.assert_any_call("o", "r", 7, [], ["bishop:findings-accepted"])
            self.assertIn("a person accepted the open review findings", comment.call_args.args[3])

    def test_a_retry_or_an_untrusted_label_does_not_accept_the_findings(self):
        for labels, labeler in ((["bishop:retry"], "o"), (["bishop:findings-accepted"], "stranger")):
            with self.subTest(labels=labels), tempfile.TemporaryDirectory() as d:
                rd = self.open_findings_run(d)
                self.run_retry(d, "any", {7: labels}, labeler=labeler)
                self.assertEqual(state.load(rd).findings_accepted, {})

    def test_retry_label_without_run_comments(self):
        with tempfile.TemporaryDirectory() as d:
            edit, comment = self.run_retry(d, "any", {8: ["bishop:retry"]})
            edit.assert_called_once_with("o", "r", 8, [], ["bishop:retry"])
            comment.assert_called_once()
            text = comment.call_args.args[3]
            self.assertTrue(text.startswith("**bishop did not retry:**"))
            self.assertIn("no run found", text)

    def test_cloud_ignores_retry_on_local_issue(self):
        with tempfile.TemporaryDirectory() as d:
            rd = make_run(d, 7, ["triaged", "failed"])
            edit, comment = self.run_retry(d, "cloud", {7: ["bishop:retry", "bishop:local"]})
            edit.assert_not_called()
            comment.assert_not_called()
            self.assertEqual(state.load(rd).stage, "failed")

    def test_local_handles_retry_on_local_issue(self):
        with tempfile.TemporaryDirectory() as d:
            rd = make_run(d, 7, ["triaged", "failed"])
            self.run_retry(d, "local", {7: ["bishop:retry", "bishop:local"]})
            self.assertEqual(state.load(rd).stage, "triaged")

    def test_cloud_approve_ignores_local_issue(self):
        with tempfile.TemporaryDirectory() as d:
            result, edit, _ = self.run_approve(d, "cloud", {7: ["bishop:approve", "bishop:local"]})
            self.assertFalse(result)
            edit.assert_not_called()

    def test_cloud_approve_takes_own_issue(self):
        with tempfile.TemporaryDirectory() as d:
            result, edit, _ = self.run_approve(d, "cloud", {9: ["bishop:approve"]})
            self.assertTrue(result)
            edit.assert_called_once_with("o", "r", 9, [], ["bishop:approve"])

    def test_retry_by_an_untrusted_labeler_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            rd = make_run(d, 7, ["triaged", "failed"])
            edit, comment = self.run_retry(d, "any", {7: ["bishop:retry"]}, labeler="mallory")
            self.assertEqual(state.load(rd).stage, "failed")
            edit.assert_called_once_with("o", "r", 7, [], ["bishop:retry"])
            self.assertIn("mallory is not a trusted labeler", comment.call_args.args[3])

    def test_approve_by_an_untrusted_labeler_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            result, edit, comment = self.run_approve(d, "any", {9: ["bishop:approve"]}, labeler="mallory")
            self.assertFalse(result)
            edit.assert_called_once_with("o", "r", 9, [], ["bishop:approve"])
            self.assertIn("not a trusted labeler", comment.call_args.args[3])
            self.assertEqual(usage.read_pause(Path(d)).get("manual"), True)

    def test_retry_with_a_failed_trust_lookup_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            rd = make_run(d, 7, ["triaged", "failed"])
            f = make_factory(d, "any")
            with mock.patch.object(gh, "list_labeled", side_effect=labeled({7: ["bishop:retry"]})), \
                    mock.patch.object(gh, "issue_trust_facts", side_effect=RuntimeError("boom")), \
                    mock.patch.object(gh, "edit_labels") as edit:
                f._retry_by_label()
            self.assertEqual(state.load(rd).stage, "failed")
            edit.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class RunManyUsageRefreshTests(unittest.TestCase):
    def run_many(self, d, snapshot_at):
        f = make_factory(d, executor=None)
        f.now = lambda: datetime(2026, 12, 6, 0, 30).astimezone()
        if snapshot_at:
            usage.save_snapshot(Path(d), usage.Snapshot(snapshot_at, [usage.Window("five_hour", 0.1, 0)]))
        with mock.patch.object(usage, "probe", return_value=None) as probe, \
                mock.patch.object(Factory, "run_issue", return_value=None):
            f.run_many([("o", "r", 1)])
        return probe

    def test_an_old_snapshot_is_read_again_before_the_first_run(self):
        with tempfile.TemporaryDirectory() as d:
            probe = self.run_many(d, "2026-12-05T21:33:00+00:00")
        probe.assert_called_once()

    def test_a_fresh_snapshot_is_not_read_again(self):
        with tempfile.TemporaryDirectory() as d:
            now = datetime(2026, 12, 6, 0, 29).astimezone().isoformat(timespec="seconds")
            probe = self.run_many(d, now)
        probe.assert_not_called()
