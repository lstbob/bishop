import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gh, gitops, notify, pipeline
from bishop.stages import ci
from bishop.state import RunState
from tests.test_sync import Env

SENTENCE_INPUT = (
    "The agent finished the first part of the work. "
    "It then found that the second part needs a decision from a person because the two services disagree about the contract. "
    "More detail follows here."
)
NO_END_INPUT = (
    "the agent found that the second part needs a decision from a person because the two services "
    "disagree about the contract and it cannot choose a side without more input from the owner"
)


def factory(**cfg):
    base = dict(
        workdir=Path("/w"), commit_trailer="Co-Authored-By: t", pr_footer="shipped by bishop",
        trigger_label="bishop",
    )
    base.update(cfg)
    return pipeline.Factory(SimpleNamespace(**base), log=lambda m: None)


class ShortReasonTests(unittest.TestCase):
    def test_short_text_unchanged(self):
        self.assertEqual(notify.short_reason("one  short\n text"), "one short text")

    def test_cut_at_sentence_end(self):
        self.assertEqual(notify.short_reason(SENTENCE_INPUT), "The agent finished the first part of the work.")

    def test_cut_at_space(self):
        self.assertEqual(
            notify.short_reason(NO_END_INPUT),
            "the agent found that the second part needs a decision from a person because the two services "
            "disagree about the contract and it cannot choose a side without…",
        )


class RenderBodyTests(unittest.TestCase):
    def render(self, **kw):
        return notify.render_body(
            now=datetime(2026, 11, 28, 20, 0), ref="o/r#1", issue_url="", prs=[], why="w", detail="",
            run_folder="/rd", cost=1.0, next="n", **kw,
        )

    def test_with_links_and_text(self):
        body = self.render(links=["[a](u)", "[b](v)"], text="full", where="node `x`")
        self.assertIn("**Links:** [a](u) · [b](v)", body)
        self.assertIn("<details>", body)
        self.assertIn("full", body)
        self.assertIn("node `x`", body)

    def test_without_links_and_text(self):
        body = self.render()
        self.assertNotIn("**Links:**", body)
        self.assertNotIn("<details>", body)


class PrLineTests(unittest.TestCase):
    def test_links_each_pr(self):
        self.assertEqual(
            notify.pr_line("o", {"r": 5, "s": 6}, "ignored"),
            "**PR:** [r#5](https://github.com/o/r/pull/5) · [s#6](https://github.com/o/s/pull/6)",
        )

    def test_none_with_reason(self):
        self.assertEqual(notify.pr_line("o", {}, "why"), "**PR:** none yet (why)")

    def test_none_without_reason(self):
        self.assertEqual(notify.pr_line("o", {}), "**PR:** none yet")


class HandleStopTests(unittest.TestCase):
    def test_long_reason(self):
        f = factory()
        st = RunState("o", "r", 1)
        st.node = "converge"
        ctx = SimpleNamespace(st=st, rd=Path("/rd"), spec_only=False, issue=None)
        with mock.patch.object(f, "notify_run") as notify_run, \
                mock.patch.object(f, "_push_wip"), \
                mock.patch.object(f, "_record_failure"), \
                mock.patch.object(pipeline.gh, "comment") as comment, \
                mock.patch.object(pipeline.gh, "edit_labels"), \
                mock.patch.object(pipeline.state, "save"):
            f._handle_stop(ctx, pipeline.Stop("needs_human", SENTENCE_INPUT))
        short = "The agent finished the first part of the work."
        self.assertEqual(st.history[-1]["note"], short)
        self.assertEqual(st.stop_text, SENTENCE_INPUT)
        notify_run.assert_not_called()
        body = comment.call_args.args[3]
        self.assertIn(f"**Reason:** {short}", body)
        self.assertIn("<details>", body)
        self.assertIn(SENTENCE_INPUT, body)

    def test_short_reason_has_no_details(self):
        f = factory()
        st = RunState("o", "r", 1)
        ctx = SimpleNamespace(st=st, rd=Path("/rd"), spec_only=False, issue=None)
        with mock.patch.object(f, "notify_run"), mock.patch.object(f, "_push_wip"), \
                mock.patch.object(f, "_record_failure"), \
                mock.patch.object(pipeline.gh, "comment") as comment, \
                mock.patch.object(pipeline.gh, "edit_labels"), mock.patch.object(pipeline.state, "save"):
            f._handle_stop(ctx, pipeline.Stop("needs_human", "short"))
        self.assertEqual(st.stop_text, "")
        self.assertNotIn("<details>", comment.call_args.args[3])

    def stop_body(self, stop, prs=None, wip_note="", ci_url=""):
        f = factory()
        st = RunState("o", "r", 1)
        st.prs = prs or {}
        st.ci_url = ci_url
        ctx = SimpleNamespace(st=st, rd=Path("/rd"), spec_only=False, issue=None)
        with mock.patch.object(f, "notify_run"), mock.patch.object(f, "_push_wip", return_value=wip_note), \
                mock.patch.object(f, "_record_failure"), \
                mock.patch.object(pipeline.gh, "comment") as comment, \
                mock.patch.object(pipeline.gh, "edit_labels"), mock.patch.object(pipeline.state, "save"):
            f._handle_stop(ctx, stop)
        return comment.call_args.args[3]

    def test_stop_comment_links_the_pr_and_the_ci_run(self):
        body = self.stop_body(pipeline.Stop("needs_human", "x"), prs={"r": 5}, ci_url="https://ci/1")
        self.assertIn("**PR:** [r#5](https://github.com/o/r/pull/5)", body)
        self.assertIn("**CI:** [last CI run](https://ci/1)", body)

    def test_stop_comment_without_pr_gives_the_wip_note(self):
        body = self.stop_body(pipeline.Stop("needs_human", "x"), wip_note="the branch has no work to push")
        self.assertIn("**PR:** none yet (the branch has no work to push)", body)

    def test_stop_without_publish_says_why_there_is_no_pr(self):
        body = self.stop_body(pipeline.Stop("needs_human", "x", publish_work=False))
        self.assertIn(f"**PR:** none yet ({pipeline.NO_PUSH_AFTER_STOP})", body)


    def test_stop_comment_keeps_error_lines_before_the_output_tail(self):
        f = factory()
        st = RunState("o", "r", 1)
        st.detail = "Failed Some.Test\n" + "\n".join(f"passed {i}" for i in range(150))
        text = f._stop_comment(SimpleNamespace(st=st, rd=Path("/rd")), "x")
        self.assertIn("Failed Some.Test", text)
        self.assertIn("passed 149", text)

    def test_clip_detail_cuts_the_middle(self):
        text = "\n".join(f"line {i}" for i in range(500))
        clipped = pipeline.clip_detail(text, max_lines=10)
        self.assertEqual(clipped.splitlines(), [f"line {i}" for i in range(5)] + ["[...]"] + [f"line {i}" for i in range(495, 500)])
        self.assertLessEqual(len(pipeline.clip_detail("x" * 100, max_chars=20)), 27)

    def test_review_stop_lists_the_findings(self):
        f = factory()
        st = RunState("o", "r", 1)
        st.node = "review"
        st.reviews = [{"findings": [{"severity": "major", "file": "a.cs", "line": 3, "title": "T", "detail": "D", "fix": "F"}]}]
        text = f._stop_comment(SimpleNamespace(st=st, rd=Path("/rd")), "x")
        self.assertIn("Findings of the last review", text)
        self.assertIn("1. [major] a.cs:3 — T: D. Suggested fix: F", text)

    def test_cloud_next_step_names_the_retry_label(self):
        f = factory()
        f.cfg.executor = "cloud"
        text = f._stop_comment(SimpleNamespace(st=RunState("o", "r", 1), rd=Path("/rd")), "x")
        self.assertIn("add the label `bishop:retry`", text)
        self.assertIn("input `clean` set to `o/r#1`", text)
        self.assertNotIn("bishop run", text)


class HandleFailureTests(unittest.TestCase):
    def failure_body(self, prs=None):
        f = factory()
        st = RunState("o", "r", 1)
        st.node = "review"
        st.prs = prs or {}
        ctx = SimpleNamespace(st=st, rd=Path("/rd"), spec_only=False, issue=None)
        with mock.patch.object(f, "notify_run"), mock.patch.object(f, "_record_failure"), \
                mock.patch.object(pipeline.gh, "comment") as comment, \
                mock.patch.object(pipeline.gh, "edit_labels"), mock.patch.object(pipeline.state, "save"):
            f._handle_failure(ctx, RuntimeError("boom"))
        return comment.call_args.args[3]

    def test_failure_comment_links_the_pr(self):
        body = self.failure_body(prs={"r": 9})
        self.assertIn("### bishop failed", body)
        self.assertIn("**PR:** [r#9](https://github.com/o/r/pull/9)", body)

    def test_failure_comment_without_pr_says_why(self):
        body = self.failure_body()
        self.assertIn(f"**PR:** none yet ({pipeline.NO_PUSH_AFTER_FAILURE})", body)


class StoppedCommentTests(unittest.TestCase):
    def test_links_the_pr(self):
        st = RunState("o", "r", 1)
        st.prs = {"r": 5}
        self.assertIn("**PR:** [r#5](https://github.com/o/r/pull/5)", pipeline.stopped_comment(st))


class PushWipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = Env(self.tmp.name)
        self.env.feature_commit()

    def ctx(self):
        ctx = self.env.ctx()
        ctx.st.prs = {}
        ctx.st.node = "converge"
        ctx.issue = SimpleNamespace(title="Do it")
        return ctx

    def test_creates_draft_pr(self):
        f = factory()
        ctx = self.ctx()
        with mock.patch.object(gh, "create_pr", return_value=9) as create, \
                mock.patch.object(gh, "edit_labels") as labels, \
                mock.patch.object(gitops, "push") as push:
            note = f._push_wip(ctx)
        self.assertTrue(create.call_args.kwargs["draft"])
        self.assertEqual(create.call_args.args[4], "[WIP] Do it")
        push.assert_called_once()
        labels.assert_called_once_with("o", "r", 9, ["bishop:needs-human"], [])
        self.assertEqual(ctx.st.prs, {"r": 9})
        self.assertEqual(note, "")

    def test_commits_uncommitted_work(self):
        f = factory()
        ctx = self.ctx()
        (self.env.wt / "c.txt").write_text("c\n")
        with mock.patch.object(gh, "create_pr", return_value=9), mock.patch.object(gh, "edit_labels"), \
                mock.patch.object(gitops, "push"), \
                mock.patch.object(gitops, "commit_all", wraps=gitops.commit_all) as commit:
            with mock.patch.dict("os.environ", {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                                                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}):
                f._push_wip(ctx)
        self.assertEqual(commit.call_args.args[1], "WIP: stopped at converge")

    def test_existing_pr_does_nothing(self):
        f = factory()
        ctx = self.ctx()
        ctx.st.prs = {"r": 5}
        with mock.patch.object(gh, "create_pr") as create, mock.patch.object(gitops, "push") as push:
            self.assertEqual(f._push_wip(ctx), "")
        create.assert_not_called()
        push.assert_not_called()

    def test_never_raises(self):
        f = factory()
        ctx = self.ctx()
        with mock.patch.object(gitops, "push", side_effect=RuntimeError("boom")):
            note = f._push_wip(ctx)
        self.assertEqual(ctx.st.prs, {})
        self.assertEqual(note, "the push failed: boom")


class CiUrlTests(unittest.TestCase):
    def test_picks_failed_link(self):
        st = RunState("o", "r", 1)
        st.prs = {"r": 4}
        ctx = SimpleNamespace(st=st)
        f = SimpleNamespace(cfg=SimpleNamespace(limits=SimpleNamespace(max_ci_rounds=3, max_ci_reruns=0)))
        checks = [{"bucket": "pass", "link": "L1"}, {"bucket": "fail", "link": "L2"}]
        with mock.patch.object(gh, "pr_checks", return_value=checks), \
                mock.patch.object(ci.time, "sleep"):
            self.assertEqual(ci.run(f, ctx), "failed")
        self.assertEqual(st.ci_url, "L2")


class PublishWorkTests(unittest.TestCase):
    def run_stop(self, stop):
        f = factory()
        st = RunState("o", "r", 1)
        ctx = SimpleNamespace(st=st, rd=Path("/rd"), spec_only=False, issue=None)
        with mock.patch.object(f, "notify_run"), mock.patch.object(f, "_push_wip") as wip, \
                mock.patch.object(f, "_record_failure"), mock.patch.object(pipeline.gh, "comment"), \
                mock.patch.object(pipeline.gh, "edit_labels"), mock.patch.object(pipeline.state, "save"):
            f._handle_stop(ctx, stop)
        return wip

    def test_stop_without_publish_skips_wip(self):
        self.run_stop(pipeline.Stop("needs_human", "x", publish_work=False)).assert_not_called()

    def test_default_stop_pushes_wip(self):
        self.run_stop(pipeline.Stop("needs_human", "x")).assert_called_once()


class PushWipSecretTests(unittest.TestCase):
    def test_secret_in_work_is_not_committed_or_pushed(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Env(tmp)
            env.feature_commit()
            ctx = env.ctx()
            ctx.st.prs = {}
            ctx.st.node = "converge"
            ctx.issue = SimpleNamespace(title="Do it")
            (env.wt / "k.txt").write_text("key AKIAABCDEFGHIJKLMNOP\n")
            f = factory()
            with mock.patch.object(gh, "create_pr") as create, mock.patch.object(gitops, "push") as push, \
                    mock.patch.object(gitops, "commit_all") as commit:
                note = f._push_wip(ctx)
            create.assert_not_called()
            push.assert_not_called()
            commit.assert_not_called()
            staged = subprocess.run(
                ["git", "-C", str(env.wt), "diff", "--cached", "--name-only"], capture_output=True, text=True
            ).stdout
            self.assertEqual(staged.strip(), "")
            self.assertTrue(note.startswith("a check stopped the push: r: secret: k.txt"), note)

    def test_no_work_gives_a_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Env(tmp)
            ctx = env.ctx()
            ctx.st.prs = {}
            ctx.st.node = "converge"
            ctx.issue = SimpleNamespace(title="Do it")
            with mock.patch.object(gh, "create_pr") as create, mock.patch.object(gitops, "push") as push:
                note = factory()._push_wip(ctx)
        create.assert_not_called()
        push.assert_not_called()
        self.assertEqual(note, "the branch has no work to push")


if __name__ == "__main__":
    unittest.main()
