import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gh, mergegate, review as rules, speclint, state
from bishop.config import Gate, Limits, Project, load_config
from bishop.context import build_context
from bishop.gh import Issue
from bishop.graph import Stop
from bishop.pipeline import Factory
from bishop.stages import finish, security, spec_lint, tests_first
from bishop.stages import gates as gate_stage
from bishop.stages import review as review_stage
from bishop.state import RunState
from tests.test_sync import Env as SyncEnv
from tests.test_sync import factory as sync_factory


def git(wt: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(wt), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def make_repo(d: str, files: dict[str, str]) -> Path:
    wt = Path(d)
    git(wt, "init", "-q", "-b", "main")
    write(wt, files)
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "base")
    git(wt, "update-ref", "refs/remotes/origin/main", "HEAD")
    return wt


def write(wt: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (wt / name).parent.mkdir(parents=True, exist_ok=True)
        (wt / name).write_text(text)


def commit(wt: Path, msg: str = "c") -> None:
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", msg)


class PatternsTest(unittest.TestCase):
    def test_review_patterns(self):
        on = Project("p", "o", ["r"], review_paths=["x/**"])
        off = Project("p", "o", ["r"], review_defaults=False, review_paths=["x/**"])
        self.assertEqual(mergegate.review_patterns(on), mergegate.SAFE_REVIEW_PATHS + ["x/**"])
        self.assertEqual(mergegate.review_patterns(off), ["x/**"])

    def test_matches_ignores_case(self):
        self.assertTrue(mergegate.matches("SRC/Security/X.cs", ["**/security/**"]))
        self.assertFalse(mergegate.matches("src/a.py", ["**/security/**"]))

    def test_digest_is_stable(self):
        self.assertEqual(mergegate.digest("a"), mergegate.digest("a"))
        self.assertNotEqual(mergegate.digest("a"), mergegate.digest("b"))

    def test_rename_holds_both_paths(self):
        with tempfile.TemporaryDirectory() as d:
            wt = make_repo(d, {"src/Security/A.cs": "a\n", "README.md": "r\n"})
            (wt / "src" / "Other").mkdir()
            git(wt, "mv", "src/Security/A.cs", "src/Other/A.cs")
            commit(wt)
            project = Project("p", "o", ["r"], review_defaults=False, review_paths=["**/security/**", "**/other/**"])
            self.assertEqual(mergegate.push_held(project, wt, "main"), ["src/Other/A.cs", "src/Security/A.cs"])

    def test_support_held_after_lock(self):
        with tempfile.TemporaryDirectory() as d:
            wt = make_repo(d, {"x/FooTests.csproj": "1\n", "a.py": "a\n"})
            project = Project("p", "o", ["r"])
            write(wt, {"x/FooTests.csproj": "2\n"})
            commit(wt)
            lock = git(wt, "rev-parse", "HEAD")
            self.assertEqual(mergegate.support_held(project, wt, "main", lock), [])
            write(wt, {"x/FooTests.csproj": "3\n"})
            commit(wt)
            self.assertEqual(mergegate.support_held(project, wt, "main", lock), ["x/FooTests.csproj"])
            self.assertEqual(mergegate.support_held(project, wt, "main", ""), ["x/FooTests.csproj"])


class CheckBranchTest(unittest.TestCase):
    def ctx(self, approved=None):
        st = RunState("o", "r", 1)
        st.push_approved = approved or {}
        return SimpleNamespace(
            base_for=lambda repo: "main", st=st,
            project=SimpleNamespace(max_diff_lines=0, review_defaults=True, review_paths=[]),
        )

    def check(self, ctx, diff="diff-1"):
        with mock.patch.object(gate_stage.guards, "branch_hits", return_value=[]), \
                mock.patch.object(gate_stage.mergegate, "push_held", return_value=[".github/ci.yml"]), \
                mock.patch.object(gate_stage.mergegate, "held_diff", return_value=diff), \
                mock.patch.object(gate_stage.gh, "comment") as comment:
            try:
                gate_stage.check_branch(ctx, "r", Path("/wt"))
            except Stop as stop:
                return stop, comment
        return None, comment

    def test_held_without_approval_stops(self):
        ctx = self.ctx()
        stop, comment = self.check(ctx)
        self.assertFalse(stop.publish_work)
        self.assertEqual(stop.stage, "needs_human")
        comment.assert_called_once()
        self.assertEqual(ctx.st.push_pending["r"], mergegate.digest("diff-1"))

    def test_held_with_approval_passes(self):
        ctx = self.ctx({"r": mergegate.digest("diff-1")})
        stop, comment = self.check(ctx)
        self.assertIsNone(stop)
        comment.assert_not_called()

    def test_older_approval_stops_again(self):
        ctx = self.ctx({"r": mergegate.digest("diff-0")})
        stop, comment = self.check(ctx)
        self.assertIsNotNone(stop)
        comment.assert_called_once()


class PushApprovedTest(unittest.TestCase):
    def factory(self, d):
        project = SimpleNamespace(owner="o", repos=["r"])
        cfg = SimpleNamespace(
            workdir=Path(d), max_parallel=2, trigger_label="bishop", executor="any",
            trusted_labelers=[], limits=Limits(), projects=[project], project_for=lambda owner, repo: project,
        )
        return Factory(cfg, log=lambda m: None)

    def make_run(self, d):
        rd = state.run_dir(Path(d), "o", "r", 7)
        st = RunState("o", "r", 7)
        st.advance("triaged")
        st.advance("needs_human")
        st.push_pending = {"r": "abc"}
        state.save(st, rd)
        return rd

    def test_resume_moves_pending_into_approved(self):
        with tempfile.TemporaryDirectory() as d:
            rd = self.make_run(d)
            with mock.patch.object(gh, "edit_labels"), mock.patch.object(gh, "comment") as comment:
                ok, _ = self.factory(d).resume("o", "r", 7, approve_push=True, accept_findings=False)
            self.assertTrue(ok)
            loaded = state.load(rd)
            self.assertEqual(loaded.push_approved, {"r": "abc"})
            self.assertEqual(loaded.push_pending, {})
            self.assertIn("approved the push", comment.call_args.args[3])

    def test_resume_without_approval_keeps_pending(self):
        with tempfile.TemporaryDirectory() as d:
            rd = self.make_run(d)
            with mock.patch.object(gh, "edit_labels"), mock.patch.object(gh, "comment"):
                self.factory(d).resume("o", "r", 7)
            self.assertEqual(state.load(rd).push_approved, {})

    def test_label_calls_resume_with_approval(self):
        with tempfile.TemporaryDirectory() as d:
            f = self.factory(d)

            def list_labeled(owner, repo, label):
                return [(7, "t")] if label == mergegate.PUSH_APPROVED_LABEL else []

            with mock.patch.object(gh, "list_labeled", side_effect=list_labeled), \
                    mock.patch.object(gh, "issue_trust_facts", return_value=gh.TrustFacts("o", set(), "o")), \
                    mock.patch.object(gh, "edit_labels") as edit, mock.patch.object(gh, "comment"), \
                    mock.patch.object(f, "resume", return_value=(True, "ok")) as resume:
                f._retry_by_label()
            resume.assert_called_once_with("o", "r", 7, approve_push=True, accept_findings=False)
            edit.assert_called_once_with("o", "r", 7, [], [mergegate.PUSH_APPROVED_LABEL])

    def test_push_wip_skips_held_files(self):
        with tempfile.TemporaryDirectory() as d:
            env = SyncEnv(d)
            env.feature_commit()
            f = Factory(SimpleNamespace(workdir=Path(d), commit_trailer="T", limits=Limits()), log=lambda m: None)
            ctx = env.ctx()
            ctx.st.prs = {}
            ctx.issue = SimpleNamespace(title="t")
            ctx.project = SimpleNamespace(max_diff_lines=0)
            with mock.patch.object(mergegate, "push_held", return_value=["x.yml"]), \
                    mock.patch("bishop.pipeline.gitops.push") as push, mock.patch.object(gh, "create_pr") as create:
                f._push_wip(ctx)
            push.assert_not_called()
            create.assert_not_called()


class FinishHoldTest(unittest.TestCase):
    def test_support_change_holds_the_merge(self):
        with tempfile.TemporaryDirectory() as d:
            wt = make_repo(d, {"a.py": "a\n", "x/FooTests.csproj": "1\n"})
            write(wt, {"x/FooTests.csproj": "2\n"})
            commit(wt)
            st = RunState("o", "r", 7)
            st.prs = {"r": 5}
            st.models = {k: "m" for k in ("plan", "tests", "implement", "review", "fix")}
            st.tests_commit = {"r": git(wt, "rev-parse", "origin/main")}
            project = Project("p", "o", ["r"])
            ctx = SimpleNamespace(
                st=st, project=project, rd=Path(d), writable=lambda: {"r": wt}, base_for=lambda r: "main",
            )
            f = SimpleNamespace(
                cfg=SimpleNamespace(auto_merge=True, auto_release=True, workdir=Path(d), limits=Limits()),
                _log=lambda s, m: None, notify_run=mock.Mock(),
            )
            with mock.patch.object(finish, "gh") as fgh, mock.patch.object(finish.state, "save"):
                finish.run(f, ctx)
            fgh.pr_merge.assert_not_called()
            self.assertEqual(st.held_files, ["r/x/FooTests.csproj"])


class TamperTest(unittest.TestCase):
    def ctx(self, wt, st):
        project = SimpleNamespace(
            test_proof=SimpleNamespace(test_globs=["**/*Tests.cs"]), spec=SimpleNamespace(dir="specs"),
        )
        return SimpleNamespace(
            e2e_repo="", e2e_configured=False, writable=lambda: {"r": wt}, base_for=lambda r: "main", st=st, project=project)

    def test_base_test_file_is_locked_by_the_merge_base(self):
        with tempfile.TemporaryDirectory() as d:
            wt = make_repo(d, {"t/FooTests.cs": "old\n", "src/a.py": "a\n"})
            git(wt, "checkout", "-q", "-b", "feature/1-x")
            write(wt, {"t/FooTests.cs": "edited\n", "src/a.py": "b\n"})
            st = RunState("o", "r", 1)
            f = SimpleNamespace(_log=lambda s, m: None)
            reverted = tests_first.tamper_step(f, self.ctx(wt, st), {})
            self.assertEqual(reverted, ["r/t/FooTests.cs"])
            self.assertEqual((wt / "t/FooTests.cs").read_text(), "old\n")
            self.assertEqual((wt / "src/a.py").read_text(), "b\n")

    def test_base_test_file_is_locked_with_a_tests_commit(self):
        with tempfile.TemporaryDirectory() as d:
            wt = make_repo(d, {"t/FooTests.cs": "old\n"})
            git(wt, "checkout", "-q", "-b", "feature/1-x")
            write(wt, {"t/NewTests.cs": "new\n"})
            commit(wt)
            st = RunState("o", "r", 1)
            st.tests_commit = {"r": git(wt, "rev-parse", "HEAD")}
            st.test_files = {"r": ["t/NewTests.cs"]}
            write(wt, {"t/FooTests.cs": "edited\n"})
            reverted = tests_first.tamper_step(SimpleNamespace(_log=lambda s, m: None), self.ctx(wt, st), {})
            self.assertEqual(reverted, ["r/t/FooTests.cs"])


class ConflictAgentTest(unittest.TestCase):
    def test_change_outside_the_conflict_is_reverted(self):
        from bishop.stages import sync
        with tempfile.TemporaryDirectory() as d:
            env = SyncEnv(d)
            env.feature_commit("a.txt", "feature\n")
            env.base_commit("a.txt", "base\n")

            def call(ctx, **kwargs):
                (env.wt / "a.txt").write_text("both\n")
                (env.wt / "c.txt").write_text("stray\n")
                return SimpleNamespace(data={"status": "done"})

            f = sync_factory(mock.Mock(side_effect=call))
            for p in (
                mock.patch.object(sync.gate_stage, "gate_pass", return_value=([], None)),
                mock.patch.object(sync.gate_stage, "check_branch"),
                mock.patch.object(sync.state, "save", lambda st, rd: None),
                mock.patch.object(sync.gitops, "push"),
                mock.patch.object(gh, "comment"),
            ):
                p.start()
                self.addCleanup(p.stop)
            sync.run(f, env.ctx())
            self.assertEqual((env.wt / "a.txt").read_text(), "both\n")
            self.assertFalse((env.wt / "c.txt").exists())


class PresetTest(unittest.TestCase):
    def ctx(self, d, mode="auto"):
        st = RunState("o", "r", 1)
        project = SimpleNamespace(gates_mode=mode, preset_extend=False)
        return SimpleNamespace(st=st, project=project, rd=Path(d), wt=Path(d) / "wt", base_for=lambda r: "main")

    def test_detects_once(self):
        with tempfile.TemporaryDirectory() as d:
            ctx = self.ctx(d)
            with mock.patch.object(gate_stage.shell, "run"), \
                    mock.patch.object(gate_stage.detect, "preset_gates", return_value=[Gate("build", ["b"])]) as detect:
                first = gate_stage.base_presets(ctx)
                second = gate_stage.base_presets(ctx)
            detect.assert_called_once()
            self.assertEqual(first, [Gate("build", ["b"])])
            self.assertEqual(second, first)

    def test_explicit_mode_returns_none(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(gate_stage.base_presets(self.ctx(d, "explicit")))

    def test_gates_for_uses_the_preset(self):
        cfg = load_config(Path(__file__).resolve().parent.parent / "bishop.example.toml")
        project = Project("p", "o", ["r"], gates_mode="auto")
        with mock.patch("bishop.detect.preset_gates") as detect:
            gates = cfg.gates_for(project, "r", None, preset=[Gate("build", ["b"])])
        detect.assert_not_called()
        self.assertEqual([g.name for g in gates], ["build"])


class PathTest(unittest.TestCase):
    def lint(self, path):
        feature = {"path": path, "content": "Feature: F\n  @unit @REQ-1\n  Scenario: A\n    When x\n    Then y\n"}
        return "\n".join(speclint.lint_features([feature], [{"id": "REQ-1"}], "none", False, "behaviour_change"))

    def test_bad_paths(self):
        for path in ("/abs/x.feature", "C:/x.feature", "a/../x.feature", "a\\b.feature"):
            self.assertIn("path must be relative", self.lint(path), path)

    def test_dots_inside_a_name_are_valid(self):
        self.assertNotIn("path must be relative", self.lint("a/..b/c.feature"))

    def test_write_outside_the_tree_stops(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(Stop):
                spec_lint._write(Path(d) / "root", "../../x.feature", "x")
            spec_lint._write(Path(d) / "root", "a/x.feature", "x")
            self.assertTrue((Path(d) / "root" / "a" / "x.feature").exists())

    def test_context_skips_paths_outside_the_tree(self):
        with tempfile.TemporaryDirectory() as d:
            wt = Path(d) / "wt"
            (wt / "src").mkdir(parents=True)
            (Path(d) / "outside.py").write_text("x")
            issue = Issue("o", "r", 1, "t", "See src/../../outside.py", [], "u", "OPEN")
            text = build_context(wt, issue, Project("p", "o", ["r"]), [], ls_files=[], grep=lambda s: [])
            self.assertNotIn("outside.py", text)


class ReviewFilterTest(unittest.TestCase):
    def finding(self, severity, file):
        return {"severity": severity, "file": file, "line": 1, "title": file, "detail": "d", "fix": "f"}

    def test_filter(self):
        changed = {"r": ["src/a.py"]}
        kept, dropped = rules.filter_findings([
            self.finding("blocker", "unchanged.py"), self.finding("minor", "other/src/a.py"),
            self.finding("minor", "r/src/a.py"), self.finding("minor", "/abs/run/r/src/a.py"),
        ], changed)
        self.assertEqual([f["file"] for f in kept], ["unchanged.py", "r/src/a.py", "/abs/run/r/src/a.py"])
        self.assertEqual([f["file"] for f in dropped], ["other/src/a.py"])

    def run_stage(self, module, data):
        st = RunState("o", "r", 1)
        st.models = {"review": "m", "security": "m"}
        ctx = SimpleNamespace(st=st, writable=lambda: {})
        f = SimpleNamespace(
            cfg=SimpleNamespace(
                limits=Limits(), fix_severities=["major"], models=SimpleNamespace(rereview="m"),
                model_for=lambda c, r: "m",
            ),
            _log=lambda s, m: None, call=lambda *a, **k: SimpleNamespace(data=data), values=lambda c: {"base": "main"},
        )
        with mock.patch.object(module, "changed_files", return_value={"r": ["a.py"]}), \
                mock.patch.object(review_stage, "scope_text", return_value=""):
            module.run(f, ctx)

    def test_changes_requested_without_findings_stops(self):
        data = {"verdict": "changes_requested", "summary": "s", "findings": []}
        for module in (review_stage, security):
            with self.assertRaises(Stop):
                self.run_stage(module, data)


if __name__ == "__main__":
    unittest.main()
