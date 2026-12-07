import unittest

from bishop import tokencheck


class ExtraScopesTests(unittest.TestCase):
    def test_read_packages_only_has_no_extra_scope(self):
        self.assertEqual(tokencheck.extra_scopes("read:packages"), [])

    def test_extra_scopes_are_listed_in_order(self):
        self.assertEqual(
            tokencheck.extra_scopes("repo, read:packages, workflow, admin:public_key"),
            ["admin:public_key", "repo", "workflow"],
        )

    def test_a_missing_header_gives_unknown(self):
        self.assertIsNone(tokencheck.extra_scopes(None))


class PackagesTokenStatusTests(unittest.TestCase):
    def test_no_token_is_not_a_warning(self):
        ok, detail = tokencheck.packages_token_status({}, fetch=lambda t: self.fail("no call"))
        self.assertTrue(ok)
        self.assertIn("not set", detail)

    def test_a_full_scope_token_is_a_warning(self):
        ok, detail = tokencheck.packages_token_status(
            {"GITHUB_PACKAGES_TOKEN": "t"}, fetch=lambda t: "repo, read:packages, workflow",
        )
        self.assertFalse(ok)
        self.assertIn("repo, workflow", detail)

    def test_a_read_packages_token_passes(self):
        ok, _ = tokencheck.packages_token_status({"GITHUB_PACKAGES_TOKEN": "t"}, fetch=lambda t: "read:packages")
        self.assertTrue(ok)

    def test_unknown_scopes_are_a_warning(self):
        ok, detail = tokencheck.packages_token_status({"GITHUB_PACKAGES_TOKEN": "t"}, fetch=lambda t: None)
        self.assertFalse(ok)
        self.assertIn("unknown", detail)

    def test_the_detail_never_holds_the_token(self):
        _, detail = tokencheck.packages_token_status(
            {"GITHUB_PACKAGES_TOKEN": "secret-value"}, fetch=lambda t: "repo, read:packages",
        )
        self.assertNotIn("secret-value", detail)
