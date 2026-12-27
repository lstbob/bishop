import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gh, proof
from bishop.graph import Stop
from bishop.stages import tests_first
from bishop.state import RunState

FEATURE = """@e2e
Feature: Audit

  @api @REQ-1
  Scenario: A staff member resolves a ticket
    Given I have submitted a ticket with subject "one"
    And I change the submitted ticket to status 2
    When I change the submitted ticket to status 3
    Then the response status is 200
"""
STEPS = """using Reqnroll;
[Binding]
public sealed class Steps
{
    [Given("I have submitted a ticket with subject {string}")]
    public void Submit(string s) { }
    [Given("I change the submitted ticket to status {int}")]
    [When("I change the submitted ticket to status {int}")]
    public void Change(int s) { }
    [Then(@"^the response status is (\\d+)$")]
    public void Status(int s) { }
}
"""
GOOD_MAP = [{"scenario": "A staff member resolves a ticket", "tests": ["Steps.cs"]}]


class ProofCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wt = Path(tmp.name)
        self.project = self.wt / "tests" / "E2E"
        (self.project / "Features").mkdir(parents=True)
        self.feature = self.project / "Features" / "audit.feature"
        self.feature.write_text(FEATURE)
        self.steps = self.project / "Steps.cs"
        self.steps.write_text(STEPS)

    def step_problems(self):
        return proof.step_problems([self.feature], self.project)


class StepTests(ProofCase):
    def test_all_steps_have_a_binding(self):
        self.assertEqual(self.step_problems(), [])

    def test_a_step_without_a_binding_is_reported(self):
        self.feature.write_text(FEATURE + "    And the stored ticket is resolved by the sub of S1\n")
        self.assertEqual(self.step_problems(), [
            'scenario "A staff member resolves a ticket": no step definition for '
            '"Then the stored ticket is resolved by the sub of S1"',
        ])

    def test_the_keyword_of_the_binding_counts(self):
        self.steps.write_text(STEPS.replace("[Given(\"I change", "[Then(\"I change"))
        self.assertEqual(len(self.step_problems()), 1)

    def test_a_step_definition_binding_matches_each_keyword(self):
        self.steps.write_text(STEPS.replace("[When(\"I change", "[StepDefinition(\"I change"))
        self.assertEqual(self.step_problems(), [])

    def test_a_commented_binding_does_not_count(self):
        self.steps.write_text(STEPS.replace("    [Then(", "    // [Then("))
        self.assertEqual(len(self.step_problems()), 1)

    def test_background_steps_are_checked(self):
        self.feature.write_text(FEATURE.replace("  @api", "  Background:\n    Given a new step\n\n  @api", 1))
        self.assertEqual(len(self.step_problems()), 1)

    def test_a_unit_scenario_needs_no_binding(self):
        self.feature.write_text(FEATURE.replace("@api", "@unit") + "    And something new\n")
        self.assertEqual(self.step_problems(), [])

    def test_outline_placeholders_are_not_checked(self):
        self.feature.write_text(FEATURE.replace("Scenario:", "Scenario Outline:").replace("status 3", "status <n>"))
        self.assertEqual(self.step_problems(), [])

    def test_a_binding_that_cannot_be_read_turns_the_check_off(self):
        self.feature.write_text(FEATURE + "    And something new\n")
        for text in ("    [Then]\n", "    [Then(Texts.Status)]\n"):
            self.steps.write_text(STEPS + text)
            self.assertEqual(self.step_problems(), [])

    def test_a_project_without_reqnroll_is_not_checked(self):
        self.steps.unlink()
        self.assertEqual(self.step_problems(), [])

    def test_a_project_with_bindings_only_in_a_template_is_not_checked(self):
        template = self.project / "templates" / "dotnet" / "Steps"
        template.mkdir(parents=True)
        self.steps.rename(template / "Steps.cs")
        self.feature.write_text(FEATURE + "    And something new\n")
        self.assertEqual(self.step_problems(), [])

    def test_a_template_binding_does_not_match_a_step_of_the_project(self):
        template = self.project / "templates"
        template.mkdir()
        (template / "Steps.cs").write_text(STEPS)
        self.steps.write_text(STEPS.replace("    [Then(", "    // [Then("))
        self.assertEqual(len(self.step_problems()), 1)

    def test_a_feature_that_a_person_moved_is_not_checked(self):
        self.feature.unlink()
        self.assertEqual(self.step_problems(), [])

    def test_cucumber_expressions(self):
        for expression, text in (
            ("I have {int} ticket(s)", "I have 1 ticket"),
            ("I have {int} ticket(s)", "I have 2 tickets"),
            ("the ticket/incident is open", "the incident is open"),
            ("I open {string} as {word}", "I open 'a b' as bob"),
            ("the page \\(new\\) opens", "the page (new) opens"),
            ("the cost is {decimal}", "the cost is 1.50"),
            ("I send (.*) to (?<name>.+)", "I send a to b"),
        ):
            with self.subTest(expression):
                self.assertTrue(proof._pattern(expression).fullmatch(text))
        self.assertFalse(proof._pattern("I have {int} tickets").fullmatch("I have two tickets"))


class MapTests(ProofCase):
    def map_problems(self, scenario_map):
        return proof.map_problems([{"path": "audit.feature", "content": FEATURE}], scenario_map, [self.wt], ["tests/**"])

    def test_a_missing_or_empty_scenario_is_reported(self):
        for scenario_map in ([], [{"scenario": "A staff member resolves a ticket", "tests": [" "]}]):
            self.assertEqual(
                self.map_problems(scenario_map),
                ['scenario "A staff member resolves a ticket": no test in scenario_map'],
            )

    def test_existing_files_and_names_pass(self):
        for test in ("Steps.cs", "tests/E2E/Steps.cs", "Steps.Submit", "Submit", "Submit (existing step)"):
            with self.subTest(test):
                self.assertEqual(self.map_problems([{"scenario": "a staff member  resolves a ticket", "tests": [test]}]), [])

    def test_a_test_that_does_not_exist_is_reported(self):
        for test in ("tests/E2E/Other.cs", "Steps.Missing"):
            with self.subTest(test):
                found = self.map_problems([{"scenario": "A staff member resolves a ticket", "tests": [test]}])
                self.assertEqual(found, [f'scenario "A staff member resolves a ticket": the test `{test}` does not exist'])


class TestsFirstTests(ProofCase):
    def run_node(self, maps):
        st = RunState("o", "r", 1)
        st.models = {"tests": "m"}
        st.plan = {"features": [{"path": "audit.feature", "content": FEATURE}]}
        ctx = SimpleNamespace(
            st=st, e2e_configured=True, rd=self.wt, writable=lambda: {"r": self.wt},
            features_root=lambda: self.project / "Features",
            project=SimpleNamespace(test_proof=SimpleNamespace(test_globs=["tests/**"])),
        )
        calls = []

        def call(_ctx, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(data={"status": "done", "scenario_map": maps[len(calls) - 1]})

        f = SimpleNamespace(call=call, _log=lambda s, m: None)
        with mock.patch.object(tests_first, "_revert_non_tests"), \
                mock.patch.object(tests_first, "commit_tests", return_value=True) as commit, \
                mock.patch.object(tests_first.state, "save"):
            try:
                return tests_first.run(f, ctx), calls, commit, st
            except Stop as exc:
                return exc, calls, commit, st

    def test_a_proven_spec_needs_one_call(self):
        result, calls, _, _ = self.run_node([GOOD_MAP])
        self.assertEqual((result, len(calls)), ("ok", 1))

    def test_a_problem_goes_back_to_the_agent_once(self):
        result, calls, _, _ = self.run_node([[], GOOD_MAP])
        self.assertEqual((result, len(calls)), ("ok", 2))
        self.assertIn("no test in scenario_map", calls[1]["suffix"])

    def test_a_second_problem_stops_the_run(self):
        self.feature.write_text(FEATURE + "    And the stored ticket has no resolver\n")
        result, calls, commit, st = self.run_node([GOOD_MAP, GOOD_MAP])
        self.assertIsInstance(result, Stop)
        self.assertEqual((result.stage, len(calls)), ("needs_human", 2))
        self.assertIn("the stored ticket has no resolver", st.detail)
        commit.assert_not_called()


class EditPrTests(unittest.TestCase):
    def test_a_pr_edit_uses_rest(self):
        with mock.patch.object(gh, "_gh") as run:
            gh.edit_pr("o", "r", 9, "title", "body")
            gh.edit_pr_body("o", "r", 9, "new")
        for call, fields in zip(run.call_args_list, ({"title": "title", "body": "body"}, {"body": "new"})):
            self.assertEqual(call.args[0], ["api", "-X", "PATCH", "repos/o/r/pulls/9", "--input", "-"])
            self.assertEqual(json.loads(call.kwargs["input"]), fields)


if __name__ == "__main__":
    unittest.main()
