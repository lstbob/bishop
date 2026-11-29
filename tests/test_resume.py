import argparse
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import cli, gh, state
from bishop.state import RunState


def make_cfg(workdir):
    return SimpleNamespace(
        workdir=Path(workdir), trigger_label="bishop",
        projects=[SimpleNamespace(owner="o", repos=["r"])],
    )


def make_run(workdir, stages):
    rd = state.run_dir(Path(workdir), "o", "r", 7)
    st = RunState("o", "r", 7)
    for stage in stages:
        st.advance(stage)
    st.claimed = True
    st.resume_after = "2030-01-01T00:00:00+00:00"
    st.gates = [{"gate": "e2e-up", "code": 1}]
    state.save(st, rd)
    return rd


class ResumeTests(unittest.TestCase):
    def run_resume(self, cfg):
        with mock.patch.object(gh, "edit_labels") as edit, mock.patch.object(gh, "comment") as comment:
            code = cli.cmd_resume(cfg, argparse.Namespace(ref="o/r#7"))
        return code, edit, comment

    def test_needs_human_run_goes_back_to_last_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            rd = make_run(d, ["triaged", "specified", "gated", "needs_human"])
            (rd / "stop-requested").write_text("now")
            code, edit, comment = self.run_resume(make_cfg(d))
            st = state.load(rd)
            self.assertEqual(code, 0)
            self.assertEqual(st.stage, "gated")
            self.assertFalse(st.claimed)
            self.assertEqual(st.resume_after, "")
            self.assertEqual(st.gates, [])
            self.assertFalse((rd / "stop-requested").exists())
            edit.assert_called_once_with(
                "o", "r", 7, ["bishop"], ["bishop:needs-human", "bishop:failed", "bishop:paused"])
            self.assertIn("bishop resumed", comment.call_args.args[3])

    def test_running_stage_is_not_resumed(self):
        with tempfile.TemporaryDirectory() as d:
            rd = make_run(d, ["triaged", "gated"])
            code, edit, comment = self.run_resume(make_cfg(d))
            st = state.load(rd)
            self.assertEqual(code, 1)
            self.assertEqual(st.stage, "gated")
            self.assertTrue(st.claimed)
            edit.assert_not_called()

    def test_missing_run_returns_1(self):
        with tempfile.TemporaryDirectory() as d:
            code, edit, comment = self.run_resume(make_cfg(d))
            self.assertEqual(code, 1)
            edit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
