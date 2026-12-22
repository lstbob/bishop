import os
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import followup, release, state
from bishop.config import Limits, Notify
from bishop.graph import Stop
from bishop.pipeline import Factory
from bishop.release import ReleaseBlocked, VersionFile
from bishop.stages import finish, pr, review, security, sync
from bishop.state import RunState


def agent_ctx(st):
    return SimpleNamespace(st=st, writable=lambda: {}, base_for=lambda r: "develop")


def agent_factory(call):
    cfg = SimpleNamespace(
        models=SimpleNamespace(rereview=""), fix_severities=["blocker"],
        limits=SimpleNamespace(max_review_rounds=3, max_security_rounds=3),
        model_for=lambda c, r: "m",
    )
    return SimpleNamespace(cfg=cfg, _log=lambda s, m: None, call=call, values=lambda ctx: {"base": "b", "worktrees": ""})


class RoundCounterTests(unittest.TestCase):
    def test_review_stop_keeps_the_round(self):
        st = RunState("o", "r", 1)
        st.models = {"review": "m"}
        f = agent_factory(mock.Mock(side_effect=Stop("needs_human", "x")))
        with self.assertRaises(Stop):
            review.run(f, agent_ctx(st))
        self.assertEqual(st.review_round, 0)

    def test_review_success_sets_the_round(self):
        st = RunState("o", "r", 1)
        st.models = {"review": "m"}
        f = agent_factory(mock.Mock(return_value=SimpleNamespace(data={"findings": [], "verdict": "approved"})))
        self.assertEqual(review.run(f, agent_ctx(st)), "ok")
        self.assertEqual(st.review_round, 1)

    def test_security_stop_keeps_the_round(self):
        st = RunState("o", "r", 1)
        st.models = {"security": "m"}
        f = agent_factory(mock.Mock(side_effect=Stop("needs_human", "x")))
        with self.assertRaises(Stop):
            security.run(f, agent_ctx(st))
        self.assertEqual(st.security_round, 0)

    def test_security_success_sets_the_round(self):
        st = RunState("o", "r", 1)
        st.models = {"security": "m"}
        f = agent_factory(mock.Mock(return_value=SimpleNamespace(data={"findings": [], "verdict": "approved"})))
        self.assertEqual(security.run(f, agent_ctx(st)), "ok")
        self.assertEqual(st.security_round, 1)


class ResetBudgetTests(unittest.TestCase):
    def test_review_node_resets_round_and_time(self):
        st = RunState("o", "r", 1, node="review", review_round=3, active_seconds=11000.0, ci_round=2)
        state.reset_budgets(st)
        self.assertEqual((st.review_round, st.active_seconds, st.ci_round), (0, 0.0, 2))

    def test_converge_node_resets_only_time(self):
        st = RunState("o", "r", 1, node="converge", review_round=3, active_seconds=11000.0)
        state.reset_budgets(st)
        self.assertEqual((st.review_round, st.active_seconds), (3, 0.0))

    def test_resume_resets_budgets(self):
        with tempfile.TemporaryDirectory() as d:
            st = RunState("o", "r", 1, stage="needs_human", node="review", review_round=3, active_seconds=11000.0)
            rd = state.run_dir(Path(d), "o", "r", 1)
            state.save(st, rd)
            factory = Factory.__new__(Factory)
            factory.cfg = SimpleNamespace(workdir=Path(d), trigger_label="bishop")
            factory._log_plain = lambda m: None
            with mock.patch("bishop.pipeline.gh"):
                ok, _ = factory.resume("o", "r", 1)
            self.assertTrue(ok)
            loaded = state.load(rd)
            self.assertEqual((loaded.review_round, loaded.active_seconds), (0, 0.0))


class SyncTests(unittest.TestCase):
    def build(self, pending):
        st = RunState("o", "r", 1)
        st.prs = {"r": 5}
        st.sync_pending = list(pending)
        wt = Path("/wt")
        ctx = SimpleNamespace(
            st=st, rd=Path("/rd"), writable=lambda: {"r": wt}, base_for=lambda r: "develop",
            branch_for=lambda r: "feature/1-x",
        )
        f = SimpleNamespace(
            cfg=SimpleNamespace(limits=SimpleNamespace(max_sync_rounds=3), commit_trailer=""),
            _log=lambda s, m: None,
        )
        return st, f, ctx

    def test_pending_with_failing_gate_stops(self):
        st, f, ctx = self.build(["r"])
        with mock.patch.object(sync, "base_moved", return_value=False), \
                mock.patch.object(sync, "merge_base") as merge, \
                mock.patch.object(sync.state, "save"), \
                mock.patch.object(sync.gate_stage, "gate_pass", return_value=([{"gate": "build"}], {"gate": "build"})):
            with self.assertRaises(Stop):
                sync.run(f, ctx)
        merge.assert_not_called()
        self.assertEqual(st.sync_pending, ["r"])

    def test_pending_with_passing_gate_pushes(self):
        st, f, ctx = self.build(["r"])
        with mock.patch.object(sync, "base_moved", return_value=False), \
                mock.patch.object(sync.state, "save"), \
                mock.patch.object(sync.gate_stage, "gate_pass", return_value=([], None)), \
                mock.patch.object(sync.gate_stage, "check_branch"), \
                mock.patch.object(sync.guards, "changed_paths", return_value=[]), \
                mock.patch.object(sync.gitops, "push") as push, \
                mock.patch.object(sync, "gh"):
            self.assertEqual(sync.run(f, ctx), "updated")
        push.assert_called_once()
        self.assertEqual(st.sync_pending, [])

    def test_gate_failure_after_merge_keeps_pending(self):
        st, f, ctx = self.build([])
        with mock.patch.object(sync, "base_moved", return_value=True), \
                mock.patch.object(sync, "merge_base"), \
                mock.patch.object(sync.state, "save"), \
                mock.patch.object(sync.gate_stage, "gate_pass", return_value=([{"gate": "build"}], {"gate": "build"})):
            with self.assertRaises(Stop):
                sync.run(f, ctx)
        self.assertEqual(st.sync_pending, ["r"])


class PrTests(unittest.TestCase):
    def test_open_with_existing_pr_edits_it(self):
        st = RunState("o", "r", 1)
        ctx = SimpleNamespace(st=st, branch_for=lambda r: "b", base_for=lambda r: "develop")
        with mock.patch.object(pr, "gh") as gh, mock.patch.object(pr.gate_stage, "check_branch"), \
                mock.patch.object(pr.gitops, "push"):
            gh.find_pr.return_value = 9
            self.assertEqual(pr._open(None, ctx, "r", Path("/wt"), "t", "body"), 9)
        gh.edit_pr.assert_called_once_with("o", "r", 9, "t", "body")
        gh.pr_ready.assert_called_once_with("o", "r", 9)
        gh.edit_labels.assert_called_once_with("o", "r", 9, [], ["bishop:needs-human"])
        gh.create_pr.assert_not_called()

    def test_run_without_commit_ahead_stops(self):
        st = RunState("o", "r", 1)
        project = SimpleNamespace(test_proof=SimpleNamespace(test_globs=[]), spec=SimpleNamespace(dir="spec"),
                                  board=SimpleNamespace(number=0))
        ctx = SimpleNamespace(
            st=st, project=project, base="develop", wt=Path("/wt"), issue=None, e2e_repo="", rd=Path("/rd"),
            e2e_configured=False,
        )
        f = SimpleNamespace(cfg=SimpleNamespace(pr_footer=""), _log=lambda s, m: None)
        with mock.patch.object(pr.globs, "changed_files", return_value=[]), \
                mock.patch.object(pr, "_ahead", return_value=0):
            with self.assertRaises(Stop):
                pr.run(f, ctx)


class FinishTests(unittest.TestCase):
    def build(self, tmp, prs):
        st = RunState("o", "r", 7)
        st.prs = prs
        st.models = {k: "m" for k in ("plan", "tests", "implement", "review", "fix")}
        project = SimpleNamespace(
            branching="gitflow", develop_branch="develop", default_branch="main", review_paths=[],
            no_checks_repos=[], version_files=[],
        )
        ctx = SimpleNamespace(st=st, project=project, rd=Path(tmp), writable=lambda: {})
        cfg = SimpleNamespace(auto_merge=True, auto_release=True, workdir=Path(tmp), limits=Limits())
        return st, SimpleNamespace(cfg=cfg, _log=lambda s, m: None), ctx

    def test_merged_pr_is_not_merged_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            st, f, ctx = self.build(tmp, {"r": 5})
            f.cfg.auto_release = False
            with mock.patch.object(finish, "gh") as gh, mock.patch.object(finish.state, "save"):
                gh.pr_state.return_value = "MERGED"
                finish.run(f, ctx)
        gh.pr_merge.assert_not_called()
        gh.edit_labels.assert_any_call("o", "r", 5, ["bishop:merged"], [])

    def test_released_repo_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            st, f, ctx = self.build(tmp, {"r": 5, "s": 6})
            st.released = {"r": "1.0.1"}
            with mock.patch.object(finish, "gh"), mock.patch.object(finish.state, "save"), \
                    mock.patch.object(release, "release", return_value="2.0.0") as rel, \
                    mock.patch.object(release.gitops, "ensure_mirror", return_value=Path(tmp)):
                finish.run(f, ctx)
        self.assertEqual(rel.call_count, 1)
        self.assertEqual(rel.call_args.args[1], "s")
        self.assertEqual(st.released, {"r": "1.0.1", "s": "2.0.0"})


class FollowupTests(unittest.TestCase):
    def test_release_error_marks_the_run_for_retry(self):
        with tempfile.TemporaryDirectory() as d:
            project = SimpleNamespace(
                branching="gitflow", develop_branch="develop", default_branch="main", no_checks_repos=[], version_files=[]
            )
            cfg = SimpleNamespace(
                workdir=Path(d), auto_release=True, limits=Limits(), notify=Notify(), trigger_label="bishop",
                project_for=lambda owner, repo: project,
            )
            factory = SimpleNamespace(cfg=cfg, _log_plain=lambda m: None, now=lambda: datetime(2026, 11, 30, 12, 0).astimezone())
            st = RunState("o", "r", 7, stage="done", awaiting_merge=True)
            st.prs = {"r": 107}
            rd = state.run_dir(Path(d), "o", "r", 7)
            state.save(st, rd)
            with mock.patch.object(followup, "gh") as gh, mock.patch.object(followup.notify, "send"), \
                    mock.patch.object(release, "release", side_effect=ReleaseBlocked("no checks")), \
                    mock.patch.object(release.gitops, "ensure_mirror", return_value=Path("/m")):
                gh.pr_state.return_value = "MERGED"
                followup.check_awaiting(factory)
            loaded = state.load(rd)
        self.assertEqual((loaded.stage, loaded.node, loaded.awaiting_merge), ("needs_human", "finish", False))
        gh.edit_labels.assert_any_call("o", "r", 7, ["bishop:needs-human"], ["bishop:ready"])

    def test_retry_after_a_release_error_releases_again(self):
        with tempfile.TemporaryDirectory() as d:
            project = SimpleNamespace(
                branching="gitflow", develop_branch="develop", default_branch="main", no_checks_repos=[], version_files=[]
            )
            factory = Factory.__new__(Factory)
            factory.cfg = SimpleNamespace(
                workdir=Path(d), auto_release=True, limits=Limits(), notify=Notify(), trigger_label="bishop",
                project_for=lambda owner, repo: project,
            )
            factory._log_plain = lambda m: None
            factory.now = lambda: datetime(2026, 11, 30, 12, 0).astimezone()
            st = RunState("o", "r", 7, awaiting_merge=True)
            st.advance("done")
            st.prs = {"r": 107}
            rd = state.run_dir(Path(d), "o", "r", 7)
            state.save(st, rd)
            with mock.patch.object(followup, "gh") as gh, mock.patch.object(followup.notify, "send"), \
                    mock.patch.object(followup.siblings, "after_merge"), \
                    mock.patch("bishop.pipeline.gh") as pipeline_gh, \
                    mock.patch.object(release, "release", side_effect=[ReleaseBlocked("no checks"), "0.1.39"]) as rel, \
                    mock.patch.object(release.gitops, "ensure_mirror", return_value=Path("/m")):
                gh.pr_state.return_value = "MERGED"
                followup.check_awaiting(factory)
                ok, _ = factory.resume("o", "r", 7)
                followup.check_awaiting(factory)
            loaded = state.load(rd)
        self.assertTrue(ok)
        self.assertEqual(rel.call_count, 2)
        self.assertEqual(loaded.released, {"r": "0.1.39"})
        self.assertFalse(loaded.awaiting_merge)
        gh.close_issue.assert_called_once()
        pipeline_gh.edit_labels.assert_called_once_with(
            "o", "r", 7, ["bishop:ready"], ["bishop:needs-human", "bishop:failed", "bishop:paused"])


class PlanVersionTests(unittest.TestCase):
    def test_cases(self):
        vf = lambda *v: [VersionFile(f"f{i}", x) for i, x in enumerate(v)]
        self.assertEqual(release.plan_version(["v1.2.3"], []), ("1.2.4", False))
        self.assertEqual(release.plan_version([], vf("1.4.1")), ("1.4.1", False))
        self.assertEqual(release.plan_version(["v1.4.1"], vf("1.4.1")), ("1.4.2", True))
        self.assertEqual(release.plan_version(["v1.4.1"], vf("1.5.0")), ("1.5.0", False))
        with self.assertRaises(ReleaseBlocked):
            release.plan_version(["v1.4.1"], vf("1.4.0"))
        with self.assertRaises(ReleaseBlocked):
            release.plan_version([], vf("1.0.0", "1.0.1"))


class VersionFileTests(unittest.TestCase):
    def test_find_and_bump(self):
        env = {
            **os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
        }

        def git(cwd, *args):
            subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, env=env)

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bare, seed, mirror = root / "origin.git", root / "seed", root / "mirrors" / "m"
            subprocess.run(["git", "init", "--bare", "-b", "develop", str(bare)], check=True, capture_output=True)
            subprocess.run(["git", "init", "-b", "develop", str(seed)], check=True, capture_output=True)
            (seed / "src" / "A").mkdir(parents=True)
            (seed / "src" / "A" / "A.csproj").write_text("<Project><Version>1.4.1</Version></Project>\n")
            (seed / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.4.1"\n')
            git(seed, "add", "-A")
            git(seed, "commit", "-m", "init")
            git(seed, "push", str(bare), "develop")
            mirror.parent.mkdir()
            subprocess.run(["git", "clone", str(bare), str(mirror)], check=True, capture_output=True)
            with mock.patch.dict(os.environ, env):
                files = release.file_versions(mirror, "origin/develop", ["**/*.csproj", "pyproject.toml"])
                self.assertEqual(
                    sorted(files), [VersionFile("pyproject.toml", "1.4.1"), VersionFile("src/A/A.csproj", "1.4.1")]
                )
                release._bump_branch(mirror, "develop", "release/1.4.2", files, "1.4.2")
            shown = subprocess.run(
                ["git", "-C", str(bare), "show", "release/1.4.2:src/A/A.csproj"],
                check=True, capture_output=True, text=True,
            ).stdout
            self.assertIn("<Version>1.4.2</Version>", shown)


class VersionFilesOptInTests(unittest.TestCase):
    def test_no_patterns_reads_no_files(self):
        with mock.patch.object(release, "_git") as git:
            self.assertEqual(release.file_versions(Path("/m"), "origin/develop", []), [])
        git.assert_not_called()

if __name__ == "__main__":
    unittest.main()
