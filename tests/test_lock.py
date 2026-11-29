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
