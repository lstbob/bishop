import json
import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace

from bishop import detect, gates, globs, shell
from bishop.config import Gate
from bishop.detect import preset_gates
from bishop.stages import gates as stage_gates

ROOT = Path(__file__).resolve().parent.parent


def git(wt: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(wt), *args], check=True, capture_output=True, text=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
    ).stdout.strip()


def make_repo(d: str) -> Path:
    wt = Path(d)
    git(wt, "init", "-q", "-b", "main")
    (wt / "README.md").write_text("x\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "base")
    git(wt, "update-ref", "refs/remotes/origin/main", git(wt, "rev-parse", "HEAD"))
    return wt


class StagedPathsTests(unittest.TestCase):
    def test_staged_and_committed_changes_are_listed(self):
        with tempfile.TemporaryDirectory() as d:
            wt = make_repo(d)
            (wt / "src").mkdir()
            (wt / "src" / "B.csproj").write_text("b\n")
            git(wt, "add", "-A")
            git(wt, "commit", "-q", "-m", "work")
            (wt / "src" / "A.csproj").write_text("a\n")
            git(wt, "add", "-A")
            self.assertEqual(sorted(globs.staged_paths(wt, "main")), ["src/A.csproj", "src/B.csproj"])

    def test_missing_base_raises_like_changed_files(self):
        with tempfile.TemporaryDirectory() as d:
            wt = make_repo(d)
            git(wt, "update-ref", "-d", "refs/remotes/origin/main")
            with self.assertRaises(shell.CommandError):
                globs.staged_paths(wt, "main")

    def test_changed_reads_the_index(self):
        with tempfile.TemporaryDirectory() as d:
            wt = make_repo(d)
            (wt / "package.json").write_text("{}\n")
            git(wt, "add", "-A")
            ctx = SimpleNamespace(writable=lambda: {"r": wt}, base_for=lambda repo: "main")
            self.assertEqual(stage_gates._changed(ctx), ["package.json"])

    def test_staged_manifest_applies_the_deps_gate(self):
        with tempfile.TemporaryDirectory() as d:
            wt = make_repo(d)
            (wt / "package.json").write_text("{}\n")
            git(wt, "add", "-A")
            ctx = SimpleNamespace(writable=lambda: {"r": wt}, base_for=lambda repo: "main")
            gate = Gate(name="deps", run=["x"], when="deps")
            self.assertTrue(gates.gate_applies(gate, set(), False, "none", stage_gates._changed(ctx), "specs"))


class DepsManifestTests(unittest.TestCase):
    def test_lock_file_applies_the_deps_gate(self):
        gate = Gate(name="deps", run=["x"], when="deps")
        for name in ("poetry.lock", "Directory.Build.props", "go.sum", "pom.xml", "gradle.lockfile"):
            self.assertTrue(gates.gate_applies(gate, set(), False, "none", [name], "specs"), name)

    def test_unrelated_file_does_not_apply(self):
        gate = Gate(name="deps", run=["x"], when="deps")
        self.assertFalse(gates.gate_applies(gate, set(), False, "none", ["README.md"], "specs"))


class NodeDefaultTestTests(unittest.TestCase):
    def names(self, test: str) -> list[str]:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "package.json").write_text(json.dumps({"scripts": {"test": test}}))
            return [g.name for g in preset_gates(root)]

    def test_full_default_adds_no_unit_gate(self):
        self.assertNotIn("unit", self.names('echo "Error: no test specified" && exit 1'))

    def test_short_default_adds_no_unit_gate(self):
        self.assertNotIn("unit", self.names('echo "Error: no test specified"'))

    def test_real_test_script_adds_unit_gate(self):
        self.assertIn("unit", self.names("jest"))


class DotnetPresetTests(unittest.TestCase):
    def test_deps_gate_carries_the_audit_script(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "A.sln").write_text("")
            deps = {g.name: g for g in preset_gates(Path(d))}["deps"]
        self.assertEqual(deps.env["BISHOP_AUDIT_PY"], detect.DOTNET_AUDIT_PY)


class DotnetAuditScriptTests(unittest.TestCase):
    def run_audit(self, body: str) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "dotnet"
            fake.write_text("#!/bin/sh\n" + body)
            fake.chmod(0o755)
            return subprocess.run(
                ["bash", "-c", f"sln=x.sln; {detect.DOTNET_AUDIT}"], cwd=d, capture_output=True, text=True,
                env={**os.environ, "PATH": f"{d}:{os.environ['PATH']}", "BISHOP_AUDIT_PY": detect.DOTNET_AUDIT_PY},
            )

    @staticmethod
    def report(severity: str) -> str:
        data = {"projects": [{"frameworks": [{"topLevelPackages": [
            {"id": "P", "vulnerabilities": [{"severity": severity}]}]}]}]}
        return f"cat <<'EOF'\n{json.dumps(data)}\nEOF\n"

    def test_high_finding_fails(self):
        self.assertEqual(self.run_audit(self.report("High")).returncode, 1)

    def test_low_finding_passes(self):
        self.assertEqual(self.run_audit(self.report("Low")).returncode, 0)

    def test_command_failure_keeps_its_exit_code(self):
        self.assertEqual(self.run_audit("exit 3\n").returncode, 3)

    def test_broken_output_fails(self):
        self.assertNotEqual(self.run_audit("echo 'not json'\n").returncode, 0)


class TsqrDepsGateTests(unittest.TestCase):
    def test_dotnet_deps_gate_matches_the_preset(self):
        data = tomllib.loads((ROOT / "projects" / "tsqr.toml").read_text())
        deps = [g for g in data["project"][0]["gate"] if g["name"] == "deps" and "env" in g]
        self.assertEqual(len(deps), 1)
        self.assertEqual(deps[0]["run"][0], detect.SLN + detect.DOTNET_AUDIT)
        self.assertEqual(deps[0]["env"]["BISHOP_AUDIT_PY"], detect.DOTNET_AUDIT_PY)


class TsqrIntegrationGateTests(unittest.TestCase):
    def test_integration_gate_uses_the_init_scripts_of_the_run(self):
        data = tomllib.loads((ROOT / "projects" / "tsqr.toml").read_text())
        project = data["project"][0]
        gate = next(g for g in project["gate"] if g["name"] == "integration")
        self.assertEqual(gate["env"]["TSQR_DEPLOY_INFRA_DIR"], "{run_dir}/tsqr-deploy/infra")
        self.assertIn("tsqr-deploy", project["context_repos"])


if __name__ == "__main__":
    unittest.main()
