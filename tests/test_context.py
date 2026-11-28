import tempfile
import unittest
from pathlib import Path

from bishop.config import Project
from bishop.context import build_context, extract_paths, extract_symbols
from bishop.gh import Issue

BODY = (
    "Change `src/App/Handler.cs:12-20` and tests/FooTests.cs. Also src/Gone.cs. "
    "Rename `CommitHandler.Execute` and `lowercase`. See README.md."
)


class ContextTest(unittest.TestCase):
    def test_extract(self):
        self.assertEqual(
            extract_paths(BODY),
            ["src/App/Handler.cs", "tests/FooTests.cs", "src/Gone.cs", "README.md"],
        )
        self.assertEqual(extract_symbols(BODY), ["CommitHandler.Execute"])

    def test_build(self):
        issue = Issue("o", "r", 1, "t", BODY, [], "u", "OPEN")
        files = ["src/App/Handler.cs", "tests/FooTests.cs", "README.md", "lib/src/Gone.cs", "f/x.feature"]
        with tempfile.TemporaryDirectory() as d:
            text = build_context(
                Path(d), issue, Project("p", "o", ["r"]), ["dotnet"],
                ls_files=files, grep=lambda s: [f"a.cs:1:{s}"],
            )
        self.assertIn("dotnet", text)
        self.assertIn("`src/App/Handler.cs`: found", text)
        self.assertIn("`src/Gone.cs`: MISSING; found elsewhere: lib/src/Gone.cs", text)
        self.assertIn("`CommitHandler.Execute`: a.cs:1:Execute", text)
        self.assertIn("- dir: `tests`", text)
        self.assertIn("- feature: `f/x.feature`", text)


if __name__ == "__main__":
    unittest.main()
