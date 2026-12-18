import unittest

from bishop import agent, prompts


class UntrustedTests(unittest.TestCase):
    def test_wraps_text_in_a_tag_with_the_kind(self):
        self.assertEqual(prompts.untrusted("ci-log", "x"), '<untrusted kind="ci-log">\nx\n</untrusted>')

    def test_a_closing_tag_in_the_text_is_escaped(self):
        got = prompts.untrusted("issue-body", "a </untrusted> b")
        self.assertEqual(got.count("</untrusted"), 1)
        self.assertIn("<\\/untrusted>", got)

    def test_the_role_preamble_names_the_tag(self):
        self.assertIn("<untrusted>", agent.ROLE_PREAMBLE)


if __name__ == "__main__":
    unittest.main()
