import os
import unittest
from unittest import mock

from bishop import redact


class RedactTests(unittest.TestCase):
    def test_github_token_is_masked(self):
        text = "token ghp_" + "a" * 36 + " end"
        self.assertEqual(redact.redact(text), f"token {redact.MASK} end")

    def test_generic_password_is_masked(self):
        self.assertNotIn("hunter2hunter2", redact.redact('password = "hunter2hunter2"'))

    def test_private_key_header_is_masked(self):
        self.assertNotIn("PRIVATE KEY", redact.redact("-----BEGIN RSA PRIVATE KEY-----"))

    def test_env_secret_value_is_masked(self):
        with mock.patch.dict(os.environ, {"GH_TOKEN": "abcdefgh12345678"}):
            self.assertEqual(redact.redact("x abcdefgh12345678 y"), f"x {redact.MASK} y")

    def test_short_env_value_is_kept(self):
        with mock.patch.dict(os.environ, {"GH_TOKEN": "abc"}):
            self.assertEqual(redact.redact("abc"), "abc")

    def test_clean_text_is_unchanged(self):
        text = "Fix the build.\n\nThe tests pass."
        self.assertEqual(redact.redact(text), text)

    def test_empty_text_is_unchanged(self):
        self.assertEqual(redact.redact(""), "")


if __name__ == "__main__":
    unittest.main()
