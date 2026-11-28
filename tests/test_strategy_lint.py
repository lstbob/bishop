import unittest

from bishop.speclint import lint_strategy

DOCS = ["**/*.md", "docs/**", "**/*.txt", "LICENSE*"]
BUG_LABELS = ["bug", "regression"]
BUG_PREFIXES = ["[Bug]", "[Hotfix]"]


def lint(strategy, files, title="[Tech] Something", labels=()):
    spec = {"test_strategy": strategy, "files": files}
    return lint_strategy(spec, title, list(labels), DOCS, BUG_LABELS, BUG_PREFIXES)


class StrategyLintTests(unittest.TestCase):
    def test_docs_only_change_may_be_docs_or_config(self):
        self.assertEqual(lint("docs_or_config", ["README.md", "docs/setup.md"]), [])

    def test_sql_file_is_not_docs(self):
        errors = lint("docs_or_config", ["infra/22-autheo-schema-hardening.sql"])
        self.assertEqual(len(errors), 1)
        self.assertIn("infra/22-autheo-schema-hardening.sql", errors[0])

    def test_bug_title_needs_behaviour_change(self):
        errors = lint("refactor", ["src/A.cs"], title="[Bug] Fix the guard")
        self.assertEqual(len(errors), 1)
        self.assertIn("behaviour_change", errors[0])

    def test_bug_label_needs_behaviour_change(self):
        errors = lint("docs_or_config", ["README.md"], labels=["Bug"])
        self.assertEqual(len(errors), 1)

    def test_bug_with_behaviour_change_passes(self):
        self.assertEqual(lint("behaviour_change", ["src/A.cs"], title="[Bug] Fix"), [])

    def test_refactor_of_code_passes(self):
        self.assertEqual(lint("refactor", ["src/A.cs"]), [])


if __name__ == "__main__":
    unittest.main()
