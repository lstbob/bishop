import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import release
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
                mock.patch("bishop.release.gh.create_pr", side_effect=[11, 12]) as create, \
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


class FinishTests(unittest.TestCase):
    def build(self, tmp, auto_merge, auto_release):
        st = RunState("o", "r", 7)
        st.prs = {"r": 5}
        st.models = {k: "m" for k in ("plan", "tests", "implement", "review", "fix")}
        project = SimpleNamespace(branching="gitflow", develop_branch="develop", default_branch="main")
        ctx = SimpleNamespace(st=st, project=project, rd=Path(tmp))
        cfg = SimpleNamespace(auto_merge=auto_merge, auto_release=auto_release, workdir=Path(tmp))
        f = SimpleNamespace(cfg=cfg, _log=lambda s, m: None)
        return st, f, ctx

    def test_auto_merge_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            st, f, ctx = self.build(tmp, True, True)
            with mock.patch.object(finish, "gh") as gh, \
                    mock.patch.object(finish.release, "release", return_value="0.2.0"), \
                    mock.patch.object(finish.gitops, "ensure_mirror", return_value=Path(tmp)), \
                    mock.patch.object(finish.state, "save"):
                self.assertEqual(finish.run(f, ctx), "ok")
        gh.pr_ready.assert_called_once_with("o", "r", 5)
        gh.pr_merge.assert_called_once_with("o", "r", 5)
        gh.close_issue.assert_called_once()
        self.assertIn("released them", gh.close_issue.call_args.args[3])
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


if __name__ == "__main__":
    unittest.main()
