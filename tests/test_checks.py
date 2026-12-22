import tempfile
import unittest
from pathlib import Path

from unittest import mock

from bishop import gh, prompts, state
from bishop.gh import checks_summary
from bishop.shell import CommandError


def c(bucket):
    return {"name": "x", "state": "", "bucket": bucket, "link": ""}


class ChecksTest(unittest.TestCase):
    def test_summary(self):
        self.assertEqual(checks_summary([]), "none")
        self.assertEqual(checks_summary([c("pass"), c("pending")]), "pending")
        self.assertEqual(checks_summary([c("pass"), c("fail"), c("pending")]), "fail")
        self.assertEqual(checks_summary([c("cancel")]), "fail")
        self.assertEqual(checks_summary([c("pass")]), "pass")
        self.assertEqual(checks_summary([c("skipping")]), "pass")


class RequiredChecksTest(unittest.TestCase):
    def test_reads_contexts_from_the_branch_rules(self):
        rules = (
            '[{"type": "deletion"},'
            ' {"type": "required_status_checks", "parameters": {"required_status_checks":'
            ' [{"context": "compose"}, {"context": "build"}]}}]'
        )
        with mock.patch.object(gh, "_gh", return_value=rules) as call:
            got = gh.required_checks("o", "r", "main")
        self.assertEqual(got, frozenset({"compose", "build"}))
        call.assert_called_once_with(["api", "repos/o/r/rules/branches/main"])

    def test_no_rules_when_the_api_fails(self):
        with mock.patch.object(gh, "_gh", side_effect=CommandError(["gh"], 1, "", "404")):
            self.assertEqual(gh.required_checks("o", "r", "main"), frozenset())


class PromptTest(unittest.TestCase):
    def test_missing_key(self):
        with self.assertRaises(KeyError):
            prompts.render("spec", owner="o")

    def test_value_is_not_rescanned(self):
        text = prompts.render("tests", **{**ALL_VALUES, "requirements": "{{x}}"})
        self.assertIn("{{x}}", text)


ALL_VALUES = {k: "v" for k in (
    "owner repo number issue_title issue_body branch base run_dir context_repos verify_commands plan "
    "acceptance files test_strategy tests_to_add requirements features context test_globs e2e_root "
    "e2e_hint worktrees traceability gates_table progress iteration trigger findings impl_notes round "
    "previous_reviews review_scope"
).split()}


class AllPromptsTest(unittest.TestCase):
    def test_every_prompt_renders(self):
        for name in ("spec", "tests", "implement", "converge", "review"):
            self.assertIn("v", prompts.render(name, **ALL_VALUES))


class StateTest(unittest.TestCase):
    def test_advance_reached(self):
        st = state.RunState("o", "r", 1)
        self.assertFalse(st.reached("specified"))
        st.advance("implemented", "note")
        self.assertTrue(st.reached("specified"))
        self.assertTrue(st.reached("implemented"))
        self.assertFalse(st.reached("pr_open"))
        self.assertEqual(st.history[-1]["note"], "note")
        st.advance("needs_human")
        self.assertFalse(st.reached("specified"))

    def test_old_state_with_verify_loads(self):
        with tempfile.TemporaryDirectory() as d:
            rd = Path(d)
            (rd / "state.json").write_text(
                '{"owner": "o", "repo": "r", "number": 1, "verify": [{"cmd": "x", "code": 0, "tail": ""}]}'
            )
            loaded = state.load(rd)
            self.assertEqual(loaded.gates, [{"cmd": "x", "code": 0, "tail": ""}])

    def test_v02_stage_migrates(self):
        with tempfile.TemporaryDirectory() as d:
            rd = Path(d)
            (rd / "state.json").write_text('{"owner": "o", "repo": "r", "number": 1, "stage": "planned"}')
            self.assertEqual(state.load(rd).stage, "specified")

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            rd = state.run_dir(Path(d), "o", "r", 5)
            self.assertIsNone(state.load(rd))
            st = state.RunState("o", "r", 5, branch="bishop/5-x", pr=9, cost_usd=1.5)
            st.advance("specified")
            state.save(st, rd)
            self.assertEqual(state.load(rd), st)
            self.assertEqual(state.list_all(Path(d)), [st])


if __name__ == "__main__":
    unittest.main()
