import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop.config import Gate
from bishop.graph import Stop
from bishop.stages import red_check
from bishop.stages.red_check import _first_error
from bishop.state import RunState

FEATURE = "Feature: a\n\n  @unit @REQ-1\n  Scenario: b\n    Given c\n"
DOCKER_DOWN = (
    "echo 'Cannot connect to the Docker daemon at unix:///var/run/docker.sock'; exit 1",
    "echo \"Failed to connect to Docker endpoint at 'unix:///var/run/docker.sock'.\"; exit 1",
)


class FirstErrorTest(unittest.TestCase):
    def test_error_line(self):
        tail = "build start\nMSBUILD : error MSB1003: Specify a project or solution file.\ndone"
        self.assertEqual(_first_error(tail), "MSBUILD : error MSB1003: Specify a project or solution file.")

    def test_last_line_without_error(self):
        self.assertEqual(_first_error("a\nb\n\n"), "b")

    def test_empty(self):
        self.assertEqual(_first_error(""), "no output")


class IntegrationRedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.wt = Path(self.tmp.name)
        self.st = RunState("o", "r", 1)
        self.st.plan = {"test_strategy": "behaviour_change", "features": [{"content": FEATURE}]}

    def gate(self, name, code, **kw):
        return Gate(name=name, run=[f"echo {name} >> ran; {code}"], **kw)

    def check(self, *found):
        ctx = SimpleNamespace(
            st=self.st, wt=self.wt, rd=self.wt, e2e_wt=None, e2e_repo="",
            project=SimpleNamespace(repos=["r"], test_proof=SimpleNamespace(mode="require")),
        )
        f = SimpleNamespace(_log=lambda s, m: None, gate_base_env=lambda: None)
        with mock.patch.object(red_check.gate_stage, "project_gates", return_value=list(found)), \
                mock.patch.object(red_check.gates, "gate_env", return_value={}):
            return red_check.run(f, ctx)

    def ran(self):
        return (self.wt / "ran").read_text().split()

    def test_failing_integration_tests_are_a_proof(self):
        self.assertEqual(self.check(self.gate("unit", "true"), self.gate("integration", "exit 1")), "ok")
        self.assertEqual(self.st.red_check["status"], "pass")
        self.assertIn("integration tests fail before the change", self.st.red_check["detail"])

    def test_failing_unit_tests_do_not_start_the_integration_tests(self):
        self.assertEqual(self.check(self.gate("unit", "exit 1"), self.gate("integration", "exit 1")), "ok")
        self.assertEqual(self.ran(), ["unit"])

    def test_passing_tests_of_both_gates_are_no_proof(self):
        found = (self.gate("unit", "true"), self.gate("integration", "true"))
        self.assertEqual(self.check(*found), "not_red")
        with self.assertRaisesRegex(Stop, "the new tests pass before the change"):
            self.check(*found)

    def test_an_infrastructure_failure_is_no_proof(self):
        for command in DOCKER_DOWN:
            with self.subTest(command), self.assertRaisesRegex(Stop, "infrastructure failure"):
                self.check(self.gate("unit", "true"), self.gate("integration", command))

    def test_a_repo_without_integration_tests_skips_the_gate(self):
        gate = self.gate("integration", "exit 1", only_if_glob="tests/**/*Integration*.csproj")
        self.assertEqual(self.check(self.gate("unit", "true"), gate), "not_red")
        self.assertEqual(self.ran(), ["unit"])


if __name__ == "__main__":
    unittest.main()
