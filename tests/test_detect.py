import json
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from bishop.detect import TEST_GLOBS, detect, node_pm, preset_gates
from bishop.globs import any_match
from bishop.initcmd import render_project_toml


def make(root: Path, *files: str, **content: str) -> Path:
    for name in files:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content.get(name, ""))
    return root


class DetectTest(unittest.TestCase):
    def test_stacks(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertEqual(detect(root), [])
            make(root, "App.sln", "package.json", "go.mod")
            self.assertEqual(detect(root), ["dotnet", "node", "go"])

    def test_dotnet_one_level_down(self):
        with tempfile.TemporaryDirectory() as d:
            make(Path(d), "src/App.sln")
            self.assertEqual(detect(Path(d)), ["dotnet"])

    def test_node_pm(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertEqual(node_pm(root), "npm")
            make(root, "yarn.lock")
            self.assertEqual(node_pm(root), "yarn")
            make(root, "pnpm-lock.yaml")
            self.assertEqual(node_pm(root), "pnpm")

    def test_node_presets(self):
        pkg = {"scripts": {"test": 'echo "Error: no test specified"', "build": "tsc"},
               "devDependencies": {"prettier": "3"}}
        with tempfile.TemporaryDirectory() as d:
            root = make(Path(d), "package.json", **{"package.json": json.dumps(pkg)})
            gates = {g.name: g for g in preset_gates(root)}
            self.assertEqual(list(gates), ["install", "format", "build", "deps"])
            self.assertEqual(gates["install"].run, ["npm ci --no-audit --no-fund"])
            self.assertEqual(gates["format"].kind, "format")

    def test_node_with_test_and_lint(self):
        pkg = {"scripts": {"test": "vitest", "lint": "eslint ."}}
        with tempfile.TemporaryDirectory() as d:
            root = make(Path(d), "package.json", "pnpm-lock.yaml", **{"package.json": json.dumps(pkg)})
            gates = {g.name: g for g in preset_gates(root)}
            self.assertEqual(list(gates), ["install", "lint", "unit", "deps"])
            self.assertEqual(gates["install"].run, ["pnpm install --frozen-lockfile"])

    def test_dotnet_presets(self):
        with tempfile.TemporaryDirectory() as d:
            gates = preset_gates(make(Path(d), "A.sln"))
            self.assertEqual([g.name for g in gates], ["format", "build", "unit", "integration", "deps"])
            self.assertTrue(gates[2].run[0].startswith("sln=$(ls"))
            self.assertEqual(gates[3].only_if_glob, "**/*Integration*.csproj")

    def test_two_stacks_prefix(self):
        with tempfile.TemporaryDirectory() as d:
            names = [g.name for g in preset_gates(make(Path(d), "go.mod", "Cargo.toml"))]
            self.assertIn("go:build", names)
            self.assertIn("rust:unit", names)

    def test_python_presets(self):
        with tempfile.TemporaryDirectory() as d:
            root = make(Path(d), "pyproject.toml", **{"pyproject.toml": "[tool.ruff]\n"})
            gates = preset_gates(root)
            self.assertEqual([g.run[0] for g in gates], ["ruff format .", "ruff check .", "python -m unittest discover -q"])

    def test_init_toml(self):
        text = render_project_toml("demo", "acme", ["api", "ui"], ["dotnet", "node"])
        self.assertIn("# detected: dotnet, node", text)
        self.assertIn('gates = "auto"', text)
        self.assertIn('repos = ["api", "ui"]', text)
        self.assertIn("# [project.e2e]", text)
        self.assertIn("[project.spec]", text)

    def test_init_knows_the_test_files_of_each_language(self):
        cases = {
            "dotnet": ["src/App/GreeterTests.cs"],
            "node": ["src/a.test.js", "a.spec.tsx", "src/a.test.mjs", "src/__tests__/a.js", "test/a.js"],
            "python": ["test_a.py", "app/a_test.py", "tests/a.py", "app/conftest.py"],
            "go": ["a_test.go", "pkg/a_test.go", "pkg/testdata/a.json"],
            "rust": ["tests/a.rs", "crates/a/tests/b.rs"],
            "maven": ["src/test/java/ATest.java", "app/src/test/java/ATest.java"],
            "gradle": ["src/test/kotlin/ATest.kt"],
        }
        code = ["src/a.js", "app/latest.py", "main.go", "src/main/java/A.java", "src/lib.rs", "src/App/A.cs"]
        self.assertEqual(set(cases), set(TEST_GLOBS))
        for stack, paths in cases.items():
            project = tomllib.loads(render_project_toml("demo", "acme", ["api"], [stack]))["project"][0]
            globs = project["test_proof"]["test_globs"]
            self.assertEqual([p for p in paths if not any_match(p, globs)], [], stack)
            self.assertEqual([p for p in code if any_match(p, globs)], [], stack)

    def test_dotnet_gate_stops_without_solution(self):
        with tempfile.TemporaryDirectory() as d:
            gate = {g.name: g for g in preset_gates(make(Path(d), "A.csproj"))}["build"]
            cmd = gate.run[0].replace("dotnet build", "echo dotnet build")
            res = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True)
            self.assertEqual(res.returncode, 2)
            self.assertIn("no .sln or .slnx file", res.stderr)

    def test_dotnet_gate_finds_solution_one_level_down(self):
        with tempfile.TemporaryDirectory() as d:
            gate = {g.name: g for g in preset_gates(make(Path(d), "src/App.sln"))}["build"]
            cmd = gate.run[0].replace("dotnet build", "echo dotnet build")
            res = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0)
            self.assertIn("src/App.sln", res.stdout)


if __name__ == "__main__":
    unittest.main()
