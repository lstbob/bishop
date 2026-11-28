import importlib.util
import unittest
from pathlib import Path

from bishop import proposals, review
from bishop.config import TestProof
from bishop.gates import run_id
from bishop.globs import classify, glob_match

ROOT = Path(__file__).resolve().parent.parent


def load_smoke():
    spec = importlib.util.spec_from_file_location("e2e_smoke", ROOT / "projects" / "tsqr" / "e2e_smoke.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


class ProposalTest(unittest.TestCase):
    def test_body(self):
        body = proposals.render_body("tsqr-communities", "Communities")
        self.assertIn("project to `tsqr-communities` that", body)
        self.assertIn("`TSQR.Communities.IntegrationTests`", body)
        self.assertNotIn("<Name>", body)
        self.assertNotIn("{repo}", body)

    def test_solution_name(self):
        self.assertEqual(proposals.solution_name(["TSQR.Communities.sln", "x"], "r"), "Communities")
        self.assertEqual(proposals.solution_name(["README.md"], "tsqr-x"), "tsqr-x")

    def test_has_integration(self):
        files = ["tests/TSQR.X.IntegrationTests/TSQR.X.IntegrationTests.csproj"]
        self.assertTrue(proposals.has_integration_project(files))
        self.assertFalse(proposals.has_integration_project(["tests/TSQR.X.Tests/TSQR.X.Tests.csproj"]))


class SmokeTest(unittest.TestCase):
    def test_build_checks(self):
        smoke = load_smoke()
        extra = [
            {"method": "GET", "path": "/api/x", "auth": True, "body": "", "expect_status": 204, "why": "x works"},
            {"method": "POST", "path": "/api/y", "auth": False, "body": "{}", "expect_status": 201, "why": ""},
        ]
        checks = smoke.build_checks(extra)
        self.assertEqual([c["name"] for c in checks[:3]], ["gateway health", "support health", "login"])
        self.assertEqual(len(checks), 8)
        self.assertEqual(checks[6]["name"], "x works")
        self.assertEqual(checks[6]["expect"], 204)
        self.assertTrue(checks[6]["auth"])
        self.assertEqual(checks[7]["name"], "POST /api/y")
        self.assertTrue(checks[0]["retry"])
        self.assertFalse(checks[3]["retry"])

    def test_format(self):
        smoke = load_smoke()
        self.assertEqual(
            smoke.format_result(True, 200, "GET", "/a", "n"), "PASS  200  GET /a  — n"
        )
        self.assertEqual(smoke.summary_line(5, 6), "e2e: 5/6 checks passed")
        check = {"expect": None, "max_status": 500}
        self.assertTrue(smoke.is_ok(check, 404))
        self.assertFalse(smoke.is_ok(check, 0))
        self.assertFalse(smoke.is_ok(check, 503))


if __name__ == "__main__":
    unittest.main()
