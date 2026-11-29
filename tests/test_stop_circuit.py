import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bishop.pipeline import STOPPED_BY_USER, Circuit
from bishop.stages.tests_first import adopt_existing_tests
from bishop.state import RunState


def run_state(stage: str, note: str) -> RunState:
    st = RunState("o", "r", 1)
    st.stage = stage
    st.history = [{"stage": stage, "note": note}]
    return st


class CircuitTest(unittest.TestCase):
    def test_user_stop_does_not_count(self):
        circuit = Circuit(2)
        circuit.record("o/r#1", run_state("needs_human", STOPPED_BY_USER))
        circuit.record("o/r#2", run_state("needs_human", STOPPED_BY_USER))
        self.assertFalse(circuit.tripped)

    def test_needs_human_counts(self):
        circuit = Circuit(2)
        circuit.record("o/r#1", run_state("needs_human", "review rounds exhausted"))
        circuit.record("o/r#2", run_state("failed", "error"))
        self.assertTrue(circuit.tripped)


def git(wt: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(wt), *args], check=True, capture_output=True)


class AdoptExistingTestsTest(unittest.TestCase):
    def test_adopts_test_files_ahead_of_base(self):
        with tempfile.TemporaryDirectory() as d:
            wt = Path(d)
            git(wt, "init", "-q", "-b", "develop")
            git(wt, "config", "user.email", "t@t")
            git(wt, "config", "user.name", "t")
            (wt / "README.md").write_text("x")
            git(wt, "add", "-A")
            git(wt, "commit", "-qm", "base")
            git(wt, "update-ref", "refs/remotes/origin/develop", "HEAD")
            (wt / "tests").mkdir()
            (wt / "tests" / "FooTests.cs").write_text("class FooTests {}")
            git(wt, "add", "-A")
            git(wt, "commit", "-qm", "tests")
            st = RunState("o", "r", 1)
            st.base = "develop"
            logs = []
            f = SimpleNamespace(_log=lambda _st, m: logs.append(m))
            ctx = SimpleNamespace(
                st=st, writable=lambda: {"r": wt},
                project=SimpleNamespace(test_proof=SimpleNamespace(test_globs=["tests/**"])),
            )
            self.assertTrue(adopt_existing_tests(f, ctx))
            self.assertEqual(st.test_files["r"], ["tests/FooTests.cs"])
            self.assertTrue(st.tests_commit["r"])

    def test_nothing_to_adopt(self):
        with tempfile.TemporaryDirectory() as d:
            wt = Path(d)
            git(wt, "init", "-q", "-b", "develop")
            git(wt, "config", "user.email", "t@t")
            git(wt, "config", "user.name", "t")
            (wt / "README.md").write_text("x")
            git(wt, "add", "-A")
            git(wt, "commit", "-qm", "base")
            git(wt, "update-ref", "refs/remotes/origin/develop", "HEAD")
            st = RunState("o", "r", 1)
            st.base = "develop"
            ctx = SimpleNamespace(
                st=st, writable=lambda: {"r": wt},
                project=SimpleNamespace(test_proof=SimpleNamespace(test_globs=["tests/**"])),
            )
            self.assertFalse(adopt_existing_tests(SimpleNamespace(_log=lambda *_: None), ctx))


if __name__ == "__main__":
    unittest.main()
