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


class RedactPatternTests(unittest.TestCase):
    def test_full_key_block_is_masked(self):
        text = "-----BEGIN RSA PRIVATE KEY-----\nMIIEabc123\nXYZdef456\n-----END RSA PRIVATE KEY-----\nafter"
        out = redact.redact(text)
        self.assertNotIn("MIIEabc123", out)
        self.assertNotIn("XYZdef456", out)
        self.assertNotIn("PRIVATE KEY", out)
        self.assertIn("after", out)

    def test_key_block_without_end_masks_the_rest(self):
        out = redact.redact("-----BEGIN PRIVATE KEY-----\nMIIEabc123\nXYZdef456")
        self.assertNotIn("MIIEabc123", out)
        self.assertNotIn("XYZdef456", out)

    def test_unquoted_password_value_is_masked(self):
        out = redact.redact("password=hunter2hunter2")
        self.assertEqual(out, f"password={redact.MASK}")

    def test_json_password_value_is_masked(self):
        out = redact.redact('{"password": "s3cr3tvalue"}')
        self.assertNotIn("s3cr3tvalue", out)
        self.assertIn('"password"', out)

    def test_bearer_token_is_masked(self):
        self.assertNotIn("abcdefghijklmnop1234", redact.redact("Authorization: Bearer abcdefghijklmnop1234"))

    def test_jwt_is_masked(self):
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.abcdefghijklmnop"
        self.assertNotIn(jwt, redact.redact(f"jwt {jwt}"))

    def test_url_password_is_masked(self):
        self.assertEqual(
            redact.redact("postgres://user:pa55word@host/db"), f"postgres://user:{redact.MASK}@host/db"
        )

    def test_sk_key_with_dash_is_masked(self):
        key = "sk-proj-" + "a" * 40
        self.assertNotIn(key, redact.redact(f"key {key}"))

    def test_aws_secret_access_key_is_masked(self):
        value = "A" * 40
        self.assertNotIn(value, redact.redact(f"aws_secret_access_key = {value}"))

    def test_prose_is_unchanged(self):
        text = "Set the token to the value from the vault."
        self.assertEqual(redact.redact(text), text)


if __name__ == "__main__":
    unittest.main()
