import unittest

from bishop.speclint import (
    lint_features, lint_requirements, lint_spec, match_pattern, parse_gherkin,
    render_traceability, traceability,
)

GOOD = """Feature: Commit
  Background:
    Given a community
  # a comment
  @REQ-1 @unit
  Scenario: Empty commit is rejected
    Given an open transaction
    When the user commits
    And the batch is empty
    Then the commit is rejected
    But nothing is stored
      | col |
  @REQ-2 @api
  Scenario Outline: List
    When the client calls GET /x
    Then the status is <code>
    Examples:
      | code |
      | 200  |
"""


def req(i, text, pattern=""):
    return {"id": f"REQ-{i}", "text": text, "pattern": pattern}


def feat(content, path="a/x.feature"):
    return {"path": path, "content": content}


class EarsTest(unittest.TestCase):
    def test_patterns(self):
        cases = {
            "The API shall return 200.": "ubiquitous",
            "When a user logs in, the API shall return a token.": "event",
            "While the batch is open, the API shall queue writes.": "state",
            "If the batch is empty, then the API shall reject it.": "unwanted",
            "Where audit is on, the API shall log writes.": "optional",
            "While open, when a user commits, the API shall store it.": "complex",
            "Where audit is on, while open, the API shall log.": "complex",
        }
        for text, expected in cases.items():
            self.assertEqual(match_pattern(text), expected, text)

    def test_negatives(self):
        self.assertIsNone(match_pattern("The system should do it."))
        self.assertIsNone(match_pattern("Make it work."))

    def test_lint_errors(self):
        errs = lint_requirements([
            req(1, "The API shall do a and the API shall do b.", "ubiquitous"),
            req(1, "The API shall respond fast.", "ubiquitous"),
            req(3, "The API should respond."),
            req(4, "When x, the API shall y.", "ubiquitous"),
            {"id": "BAD", "text": "The API shall y.", "pattern": ""},
        ])
        text = "\n".join(errs)
        self.assertIn('REQ-1: one requirement per "shall"', text)
        self.assertIn("REQ-1: duplicate id", text)
        self.assertIn('REQ-1: vague word "fast"', text)
        self.assertIn('REQ-3: not EARS: "The API should respond."', text)
        self.assertIn("REQ-4: declared pattern ubiquitous but the text is event", text)
        self.assertIn("BAD: id must match", text)

    def test_clean(self):
        self.assertEqual(lint_requirements([req(1, "The API shall return 200.", "ubiquitous")]), [])


class GherkinTest(unittest.TestCase):
    def test_parse(self):
        feature = parse_gherkin(GOOD)
        self.assertEqual(feature.title, "Commit")
        self.assertEqual(len(feature.background), 1)
        first, second = feature.scenarios
        self.assertEqual([s.kind for s in first.steps], ["given", "when", "when", "then", "then"])
        self.assertEqual(first.steps[-1].extra, ["| col |"])
        self.assertIn("@REQ-1", first.tags)
        self.assertTrue(second.outline and second.has_examples)
        self.assertEqual(second.tags[-2:], ["@REQ-2", "@api"])


class FeatureLintTest(unittest.TestCase):
    reqs = [req(1, "The API shall a."), req(2, "The API shall b.")]

    def lint(self, features, strategy="behaviour_change", ui="none", api=False):
        return lint_features(features, self.reqs, ui, api, strategy)

    def test_good(self):
        self.assertEqual(self.lint([feat(GOOD)], api=True), [])

    def test_errors(self):
        bad = """Feature: F
  Scenario: A
    Then x
    When y
  Scenario: A
    Given only
"""
        text = "\n".join(self.lint([feat(bad, "x/../y.txt")]))
        for needle in ("path must be relative", "no @REQ-n tag", "Then before the first When", "no When step",
                       "duplicate scenario name", "exactly one of", "REQ-1 has no scenario"):
            self.assertIn(needle, text)

    def test_missing_feature_and_scenarios(self):
        text = "\n".join(self.lint([feat("Scenario: X\n")]))
        self.assertIn("missing Feature:", text)
        self.assertIn("feature has no scenario", self.lint([feat("Feature: F\n")])[0])

    def test_unknown_req(self):
        content = "Feature: F\n  @REQ-9 @unit\n  Scenario: S\n    When a\n    Then b\n"
        self.assertTrue(any("@REQ-9 is not a requirement" in e for e in self.lint([feat(content)])))

    def test_impacts(self):
        content = GOOD.replace("@api", "@unit")
        errs = self.lint([feat(content)], ui="changed", api=True)
        self.assertTrue(any("ui_impact" in e for e in errs))
        self.assertTrue(any("api_impact" in e for e in errs))

    def test_strategy_table(self):
        self.assertEqual(lint_features([feat(GOOD)], self.reqs, "none", False, "docs_or_config"),
                         ["docs_or_config needs no scenarios"])
        self.assertEqual(lint_features([], self.reqs, "none", False, "docs_or_config"), [])
        partial = "Feature: F\n  @REQ-1 @unit\n  Scenario: S\n    When a\n    Then b\n"
        self.assertEqual(lint_features([feat(partial)], self.reqs, "none", False, "refactor"), [])
        self.assertEqual(lint_features([], self.reqs, "none", False, "refactor"), [])

    def test_lint_spec_requires_requirements(self):
        spec = {"test_strategy": "behaviour_change", "requirements": [], "features": []}
        self.assertIn("the spec has no requirements", lint_spec(spec))
        spec["test_strategy"] = "docs_or_config"
        self.assertEqual(lint_spec(spec), [])


class TraceTest(unittest.TestCase):
    def test_rows_and_render(self):
        reqs = [req(1, "The API shall a."), req(2, "The API shall b."), req(3, "The API shall c.")]
        rows = traceability(reqs, [feat(GOOD)])
        self.assertEqual(rows[0], {"req": "REQ-1", "scenarios": ["Empty commit is rejected"], "levels": ["unit"]})
        self.assertEqual(rows[2]["scenarios"], [])
        text = render_traceability(rows, {"unit": "pass", "api": "skipped"})
        self.assertIn("| Requirement | Scenarios | Level | Result |", text)
        self.assertIn("| REQ-1 | Empty commit is rejected | unit | unit: pass |", text)
        self.assertIn("| REQ-2 | List | api | api: skipped |", text)
        self.assertIn("| REQ-3 | - | - | - |", text)


if __name__ == "__main__":
    unittest.main()
