import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bishop.stages import spec_lint

UNIT = """Feature: Password policy
  @unit @REQ-1
  Scenario: A short password is rejected
    When a user registers with a short password
    Then the request is rejected
"""

API = """Feature: Policy through the API
  @api @REQ-2
  Scenario: Registration with a short password returns 400
    When the visitor registers with a short password
    Then the response has status 400
"""

TAGGED_API = "@e2e\n" + API

MIXED = """Feature: Loans
  Only the holder can return an item.

  Background:
    Given the library is open

  @unit @REQ-1
  Scenario: A member cannot return another member's item
    When member 8 returns the item of member 7
    Then the return is rejected

  # over HTTP
  @api @REQ-1
  Scenario: Return by a non-holder returns 403
    When member 8 returns the item of member 7 over HTTP
    Then the response status is 403

  @unit @REQ-2
  Scenario Outline: The holder returns the item
    When member <id> returns the item
    Then the item is available

    Examples:
      | id |
      | 7  |
"""


class FakeCtx:
    def __init__(self, tmp, features, e2e_on=True, tag="@e2e"):
        root = Path(tmp)
        self.rd = root / "run"
        self.wt = root / "wt"
        self.e2e_configured = e2e_on
        self.e2e = SimpleNamespace(feature_tag=tag)
        self.project = SimpleNamespace(spec=SimpleNamespace(commit=True))
        self.st = SimpleNamespace(plan={"requirements": [], "features": features})

    def spec_dir(self):
        return "specs/24-policy"

    def features_root(self):
        return self.wt / "tests/E2E/Features" if self.e2e_configured else self.spec_features_root()

    def spec_features_root(self):
        return self.wt / "specs/24-policy/features"


class WriteSpecTests(unittest.TestCase):
    def write(self, features, **kw):
        tmp = tempfile.mkdtemp()
        ctx = FakeCtx(tmp, features, **kw)
        spec_lint.write_spec(ctx)
        return ctx.wt

    def test_a_unit_only_feature_goes_to_the_spec_folder(self):
        wt = self.write([{"path": "specs/24/policy.feature", "content": UNIT}])
        self.assertTrue((wt / "specs/24-policy/features/specs/24/policy.feature").exists())
        self.assertFalse((wt / "tests/E2E/Features/specs/24/policy.feature").exists())

    def test_an_api_feature_goes_to_the_e2e_folder_with_the_feature_tag(self):
        wt = self.write([{"path": "api.feature", "content": API}])
        text = (wt / "tests/E2E/Features/api.feature").read_text()
        self.assertTrue(text.startswith("@e2e\nFeature: Policy through the API"))

    def test_an_existing_feature_tag_is_not_added_twice(self):
        wt = self.write([{"path": "api.feature", "content": TAGGED_API}])
        text = (wt / "tests/E2E/Features/api.feature").read_text()
        self.assertEqual(text.count("@e2e"), 1)

    def test_no_tag_is_added_when_none_is_configured(self):
        wt = self.write([{"path": "api.feature", "content": API}], tag="")
        self.assertEqual((wt / "tests/E2E/Features/api.feature").read_text(), API)

    def test_a_mixed_feature_puts_the_system_scenarios_in_the_e2e_folder(self):
        wt = self.write([{"path": "loans.feature", "content": MIXED}])
        text = (wt / "tests/E2E/Features/loans.feature").read_text()
        self.assertTrue(text.startswith("@e2e\nFeature: Loans\n  Only the holder can return an item."))
        self.assertIn("Given the library is open", text)
        self.assertIn("  # over HTTP\n  @api @REQ-1\n  Scenario: Return by a non-holder returns 403", text)
        self.assertNotIn("@unit", text)

    def test_a_mixed_feature_puts_the_other_scenarios_in_the_spec_folder(self):
        wt = self.write([{"path": "loans.feature", "content": MIXED}])
        text = (wt / "specs/24-policy/features/loans.feature").read_text()
        self.assertTrue(text.startswith("Feature: Loans"))
        self.assertIn("Given the library is open", text)
        self.assertIn("Scenario: A member cannot return another member's item", text)
        self.assertIn("      | 7  |\n", text)
        self.assertNotIn("@api", text)
        self.assertNotIn("@e2e", text)

    def test_without_an_e2e_suite_every_feature_goes_to_the_spec_folder_unchanged(self):
        wt = self.write([{"path": "api.feature", "content": API}], e2e_on=False)
        self.assertEqual((wt / "specs/24-policy/features/api.feature").read_text(), API)
