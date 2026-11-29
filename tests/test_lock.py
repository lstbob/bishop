import os
import tempfile
import unittest
from pathlib import Path

from bishop import state


class RunLockTests(unittest.TestCase):
    def test_second_acquire_fails_while_the_owner_lives(self):
        with tempfile.TemporaryDirectory() as tmp:
            rd = Path(tmp) / "run"
            self.assertTrue(state.acquire_lock(rd))
            self.assertFalse(state.acquire_lock(rd))
            state.release_lock(rd)
            self.assertTrue(state.acquire_lock(rd))
            state.release_lock(rd)

    def test_stale_lock_of_a_dead_process_is_taken_over(self):
        with tempfile.TemporaryDirectory() as tmp:
            rd = Path(tmp) / "run"
            rd.mkdir()
            (rd / "run.lock").write_text("999999999")
            self.assertTrue(state.acquire_lock(rd))
            self.assertEqual((rd / "run.lock").read_text(), str(os.getpid()))
            state.release_lock(rd)
            self.assertFalse((rd / "run.lock").exists())


if __name__ == "__main__":
    unittest.main()


class CircuitSkipTests(unittest.TestCase):
    def test_runs_not_started_do_not_count(self):
        from bishop.pipeline import Circuit
        c = Circuit(3)
        failed = state.RunState("o", "r", 1)
        failed.stage = "failed"
        skipped = state.RunState("o", "r", 2)
        skipped.stage = "not_started"
        c.record("o/r#1", failed)
        for n in range(5):
            c.record(f"o/r#{n + 2}", skipped)
        self.assertEqual(c.streak, 1)
        self.assertFalse(c.tripped)
