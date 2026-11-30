import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock

from bishop import cli
from bishop.state import RunState


def run_state(repo: str, prs: dict, pr: int | None = None) -> RunState:
    st = RunState("o", repo, 6)
    st.prs = prs
    st.pr = pr
    return st


class PrCellTest(unittest.TestCase):
    def test_own_repo_pr(self):
        self.assertEqual(cli._pr_cell(run_state("ui", {"ui": 12})), "#12")

    def test_prs_of_other_repos(self):
        self.assertEqual(cli._pr_cell(run_state("ui", {"ui": 12, "deploy": 7})), "#12,deploy#7")

    def test_falls_back_to_pr(self):
        self.assertEqual(cli._pr_cell(run_state("ui", {}, 3)), "#3")

    def test_no_pr(self):
        self.assertEqual(cli._pr_cell(run_state("ui", {})), "-")


class StatusTableTest(unittest.TestCase):
    def test_status_shows_the_prs(self):
        st = run_state("ui", {"ui": 12})
        st.history = [{"stage": "needs_human", "note": "stopped"}]
        out = io.StringIO()
        with mock.patch("bishop.cli.state.list_all", return_value=[st]), \
                mock.patch("bishop.cli._usage_line", return_value="usage"), redirect_stdout(out):
            self.assertEqual(cli.cmd_status(SimpleNamespace(workdir="."), SimpleNamespace()), 0)
        self.assertIn("#12", out.getvalue())


if __name__ == "__main__":
    unittest.main()
