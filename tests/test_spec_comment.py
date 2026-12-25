import unittest
from types import SimpleNamespace
from unittest import mock

from bishop import publish
from bishop.stages import spec_lint
from bishop.state import RunState

SPEC = {
    "requirements": [{"id": "REQ-1", "pattern": "ubiquitous", "text": "The system shall reject short passwords."}],
    "features": [{
        "path": "policy.feature",
        "content": "Feature: Policy\n  @unit @REQ-1\n  Scenario: Short password\n    When a\n    Then b\n",
    }],
}


def state(**kw):
    return RunState("o", "r", 1, plan=SPEC, **kw)


class RenderSpecTest(unittest.TestCase):
    def test_holds_requirements_features_and_traceability(self):
        body = publish.render_spec(SPEC)
        self.assertTrue(body.startswith(publish.SPEC_MARKER))
        self.assertIn("REQ-1 (ubiquitous): The system shall reject short passwords.", body)
        self.assertIn("Scenario: Short password", body)
        self.assertIn("| REQ-1 | Short password | unit | - |", body)

    def test_long_features_become_a_file_list(self):
        long = {**SPEC, "features": [{
            "path": "policy.feature", "content": SPEC["features"][0]["content"] + "    # x\n" * publish.MAX_SPEC_CHARS,
        }]}
        body = publish.render_spec(long)
        self.assertLessEqual(len(body), publish.MAX_SPEC_CHARS)
        self.assertIn("- `policy.feature`", body)
        self.assertNotIn("```gherkin", body)
        self.assertIn("| REQ-1 | Short password | unit | - |", body)

    def test_long_requirements_are_cut(self):
        long = {**SPEC, "requirements": [{"id": "REQ-1", "text": "x" * 100_000}]}
        body = publish.render_spec(long)
        self.assertLess(len(body), 65_536)
        self.assertIn("the rest is not shown", body)


class PublishSpecTest(unittest.TestCase):
    def test_first_call_creates_and_second_call_updates(self):
        st = state()
        with mock.patch.object(publish.gh, "create_comment", return_value=9) as create, \
                mock.patch.object(publish.gh, "update_comment") as update:
            publish.publish_spec(st)
            publish.publish_spec(st)
        create.assert_called_once_with("o", "r", 1, publish.render_spec(SPEC))
        update.assert_called_once_with("o", "r", 9, publish.render_spec(SPEC))

    def test_failure_is_logged_not_raised(self):
        st, logs = state(), []
        with mock.patch.object(publish.gh, "create_comment", side_effect=RuntimeError("boom")):
            publish.publish_spec(st, logs.append)
        self.assertEqual(st.spec_comment, 0)
        self.assertIn("spec comment failed", logs[0])


class SpecLintPublishTest(unittest.TestCase):
    def run_node(self, errors=(), approve=False, spec_only=False):
        spec = SimpleNamespace(approve=approve, docs_globs=[], bug_labels=[], bug_title_prefixes=[])
        ctx = SimpleNamespace(
            st=state(), project=SimpleNamespace(spec=spec), spec_only=spec_only,
            issue=SimpleNamespace(title="t", labels=[]),
        )
        f = SimpleNamespace(
            _log=lambda *a: None, _log_plain=lambda *a: None,
            cfg=SimpleNamespace(limits=SimpleNamespace(max_spec_fixes=2)),
        )
        with mock.patch.object(spec_lint.speclint, "lint_strategy", return_value=[]), \
                mock.patch.object(spec_lint.speclint, "lint_spec", return_value=list(errors)), \
                mock.patch.object(spec_lint, "write_spec"), \
                mock.patch.object(spec_lint.publish, "publish_spec") as published:
            return spec_lint.run(f, ctx), published.call_count

    def test_posts_after_a_clean_lint(self):
        self.assertEqual(self.run_node(), ("ok", 1))

    def test_does_not_post_a_spec_with_errors(self):
        self.assertEqual(self.run_node(errors=["bad"]), ("errors", 0))

    def test_the_gate_posts_when_approval_is_on(self):
        self.assertEqual(self.run_node(approve=True), ("ok", 0))

    def test_spec_command_does_not_post(self):
        self.assertEqual(self.run_node(spec_only=True), ("ok", 0))
