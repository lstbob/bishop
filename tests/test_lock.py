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
            self.assertEqual((rd / "run.lock").read_text().split()[0], str(os.getpid()))
            state.release_lock(rd)
            self.assertFalse((rd / "run.lock").exists())

    def test_lock_of_a_reused_pid_after_a_reboot_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            rd = Path(tmp) / "run"
            rd.mkdir()
            (rd / "run.lock").write_text(f"{os.getpid()} other-boot-id 1")
            self.assertTrue(state.acquire_lock(rd))
            state.release_lock(rd)

    def test_lock_of_a_reused_pid_with_other_start_ticks_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            rd = Path(tmp) / "run"
            rd.mkdir()
            (rd / "run.lock").write_text(f"{os.getpid()} {state._boot_id()} 1")
            self.assertTrue(state.acquire_lock(rd))
            state.release_lock(rd)

    def test_lock_with_boot_id_and_ticks_of_a_live_process_is_held(self):
        with tempfile.TemporaryDirectory() as tmp:
            rd = Path(tmp) / "run"
            rd.mkdir()
            pid = os.getpid()
            (rd / "run.lock").write_text(f"{pid} {state._boot_id()} {state._start_ticks(pid)}")
            self.assertFalse(state.acquire_lock(rd))

    def test_old_format_lock_of_a_live_pid_is_held(self):
        with tempfile.TemporaryDirectory() as tmp:
            rd = Path(tmp) / "run"
            rd.mkdir()
            (rd / "run.lock").write_text(str(os.getpid()))
            self.assertFalse(state.acquire_lock(rd))

    def test_release_removes_the_new_format_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            rd = Path(tmp) / "run"
            self.assertTrue(state.acquire_lock(rd))
            self.assertEqual(len((rd / "run.lock").read_text().split()), 3)
            state.release_lock(rd)
            self.assertFalse((rd / "run.lock").exists())

    def test_start_ticks_of_this_process_is_a_number(self):
        self.assertTrue(state._start_ticks(os.getpid()).isdigit())
        self.assertEqual(state._start_ticks(999999999), "")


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


class PrTitleTests(unittest.TestCase):
    def test_title_comes_from_the_issue_without_prefix_and_parent(self):
        from bishop.stages.pr import pr_title
        self.assertEqual(
            pr_title("[Bug] Remove the commit retry (Part of lstbob/tsqr-domain#5)", "Pin a package", 32),
            "Remove the commit retry",
        )

    def test_falls_back_to_the_commit_subject(self):
        from bishop.stages.pr import pr_title
        self.assertEqual(pr_title("", "Fix the guard", 46), "Fix the guard")
        self.assertEqual(pr_title("", "", 46), "Implement #46")
