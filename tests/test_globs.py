import unittest

from bishop import review
from bishop.config import TestProof
from bishop.gates import run_id
from bishop.globs import classify, glob_match


class GlobTest(unittest.TestCase):
    def test_matching(self):
        self.assertTrue(glob_match("tests/Foo/BarTests.cs", "tests/**"))
        self.assertTrue(glob_match("tests/Foo/BarTests.cs", "**/*Tests.cs"))
        self.assertTrue(glob_match("FooTests.cs", "**/*Tests.cs"))
        self.assertTrue(glob_match("src/A.cs", "src/**"))
        self.assertFalse(glob_match("src/A.cs", "tests/**"))
        self.assertFalse(glob_match("src/A.cs", "**/*Tests.cs"))

    def test_classify(self):
        proof = TestProof(code_globs=["src/**", "tests/**"])
        files = [
            ("A", "tests/FooTests.cs"),
            ("M", "src/A.cs"),
            ("D", "src/Old.cs"),
            ("R", "src/New.cs"),
            ("M", "README.md"),
        ]
        tests, code = classify(files, proof)
        self.assertEqual(tests, ["tests/FooTests.cs"])
        self.assertEqual(code, ["src/A.cs", "src/New.cs"])


class RunIdTest(unittest.TestCase):
    def test_sanitize(self):
        self.assertEqual(run_id("TSQR_Communities", 32), "tsqr-communities-32")
        self.assertEqual(run_id("tsqr-ui", 5), "tsqr-ui-5")


class GatesTableTest(unittest.TestCase):
    def test_render(self):
        entries = [
            {"gate": "build", "cmd": "a", "code": 0, "tail": "", "seconds": 5.4},
            {"gate": "build", "cmd": "b", "code": 0, "tail": "", "seconds": 6.6},
            {"gate": "integration", "status": "skipped", "reason": "no file matches x"},
            {"gate": "test proof", "status": "pass", "detail": "3 fail on main", "seconds": 41.2},
        ]
        text = review.render_gates_table(entries)
        self.assertIn("**bishop gates**", text)
        self.assertIn("| build | pass | 12 s |", text)
        self.assertIn("| integration | skipped: no file matches x | - |", text)
        self.assertIn("| test proof | pass: 3 fail on main | 41 s |", text)

    def test_empty(self):
        self.assertIn("No gates for this repo.", review.render_gates_table([]))


if __name__ == "__main__":
    unittest.main()
