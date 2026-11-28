import unittest

from bishop.gh import parse_ref
from bishop.gitops import slugify


class RefTest(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(parse_ref("acme/api#12", None), ("acme", "api", 12))
        self.assertEqual(parse_ref("api#12", "acme"), ("acme", "api", 12))
        self.assertEqual(
            parse_ref("https://github.com/acme/api/issues/12", None), ("acme", "api", 12)
        )

    def test_bad(self):
        with self.assertRaisesRegex(ValueError, "bad issue ref: api#12"):
            parse_ref("api#12", None)
        with self.assertRaisesRegex(ValueError, "bad issue ref: nonsense"):
            parse_ref("nonsense", "acme")

    def test_slugify(self):
        title = "[Bug] Remove the commit retry that commits an empty transaction (Part of lstbob/tsqr-domain#5)"
        self.assertEqual(slugify(title), "remove-the-commit-retry-that-commits-an")
        self.assertEqual(slugify("Hello,  World!"), "hello-world")


if __name__ == "__main__":
    unittest.main()
