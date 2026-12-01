import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gh, state, usage
from bishop.config import Improve, Limits, Notify
from bishop.pipeline import CLOSED_ON_GITHUB, Factory
from bishop.state import RunState


def make_factory(workdir):
    cfg = SimpleNamespace(
        workdir=Path(workdir), max_parallel=2, trigger_label="bishop", executor="any",
        max_cost_usd_per_day=150.0, max_consecutive_failures=3,
        limits=Limits(), notify=Notify(), improve=Improve(), projects=[SimpleNamespace(owner="o", repos=["r"])],
    )
    cfg.agent = SimpleNamespace(claude_bin="claude")
    usage.save_snapshot(cfg.workdir, usage.Snapshot(datetime.now().astimezone().isoformat(), []))
    return Factory(cfg, log=lambda msg: None)


def seed(workdir, number, stage):
    st = RunState("o", "r", number)
    st.advance(stage)
    state.save(st, state.run_dir(Path(workdir), "o", "r", number))


def stage_of(workdir, number):
    return state.load(state.run_dir(Path(workdir), "o", "r", number))


def issue_states(**by_number):
    return lambda owner, repo, number: by_number.get(f"n{number}", "OPEN")


class CloseFinishedRunsTests(unittest.TestCase):
    def test_closed_issue_marks_needs_human_run_closed(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            seed(d, 1, "needs_human")
            with mock.patch.object(gh, "issue_state", side_effect=issue_states(n1="CLOSED")), \
                    mock.patch.object(gh, "edit_labels") as edit:
                f._close_finished_runs()
            loaded = stage_of(d, 1)
            self.assertEqual(loaded.stage, "closed")
            self.assertEqual(loaded.history[-1]["note"], CLOSED_ON_GITHUB)
            edit.assert_called_once_with("o", "r", 1, [], ["bishop:needs-human", "bishop:failed"])

    def test_failed_run_is_closed_too(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            seed(d, 2, "failed")
            with mock.patch.object(gh, "issue_state", side_effect=issue_states(n2="CLOSED")), \
                    mock.patch.object(gh, "edit_labels"):
                f._close_finished_runs()
            self.assertEqual(stage_of(d, 2).stage, "closed")

    def test_open_issue_keeps_stage(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            seed(d, 3, "needs_human")
            with mock.patch.object(gh, "issue_state", side_effect=issue_states(n3="OPEN")), \
                    mock.patch.object(gh, "edit_labels") as edit:
                f._close_finished_runs()
            self.assertEqual(stage_of(d, 3).stage, "needs_human")
            edit.assert_not_called()

    def test_other_stages_are_not_checked(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            seed(d, 4, "done")
            seed(d, 5, "implemented")
            with mock.patch.object(gh, "issue_state") as issue, \
                    mock.patch.object(gh, "edit_labels"):
                f._close_finished_runs()
            issue.assert_not_called()

    def test_closed_is_terminal(self):
        self.assertIn("closed", state.TERMINAL)

    def test_lookup_error_is_logged_and_skipped(self):
        def lookup(owner, repo, number):
            if number == 6:
                raise RuntimeError("boom")
            return "CLOSED"

        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            seed(d, 6, "failed")
            seed(d, 7, "failed")
            with mock.patch.object(gh, "issue_state", side_effect=lookup), \
                    mock.patch.object(gh, "edit_labels"):
                f._close_finished_runs()
            self.assertEqual(stage_of(d, 6).stage, "failed")
            self.assertEqual(stage_of(d, 7).stage, "closed")


if __name__ == "__main__":
    unittest.main()
