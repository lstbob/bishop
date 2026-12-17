import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from bishop import shell


def alive(seconds: str) -> bool:
    out = subprocess.run(["pgrep", "-a", "-x", "sleep"], capture_output=True, text=True).stdout
    return any(line.split()[2:] == [seconds] for line in out.splitlines())


class ShellTests(unittest.TestCase):
    def test_run_shell_is_not_a_login_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _ = shell.run_shell("shopt -q login_shell", Path(tmp), timeout=5)
            self.assertEqual(code, 1)

    def test_timeout_kills_the_process_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            start = time.time()
            code, out = shell.run_shell("sleep 30 & echo started; wait", Path(tmp), timeout=1)
            self.assertEqual(code, 124)
            self.assertLess(time.time() - start, 4)
            self.assertIn("timed out", out)
            self.assertIn("started", out)

    def test_timeout_leaves_no_child_alive(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _ = shell.run_shell("sleep 31 & wait", Path(tmp), timeout=1)
            self.assertEqual(code, 124)
            time.sleep(0.3)
            self.assertFalse(alive("31"))

    def test_run_raises_timeout_and_kills_the_group(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            shell.run(["bash", "-c", "sleep 32 & wait"], timeout=1)
        time.sleep(0.3)
        self.assertFalse(alive("32"))

    def test_run_ok(self):
        self.assertEqual(shell.run(["true"]).returncode, 0)

    def test_run_failure_raises(self):
        with self.assertRaises(shell.CommandError) as caught:
            shell.run(["sh", "-c", "exit 3"])
        self.assertEqual(caught.exception.code, 3)

    def test_run_without_check_returns_the_code(self):
        self.assertEqual(shell.run(["sh", "-c", "exit 3"], check=False).returncode, 3)

    def test_run_passes_input(self):
        self.assertEqual(shell.run(["cat"], input="x").stdout, "x")

    def test_run_separates_stderr(self):
        proc = shell.run(["sh", "-c", "echo out; echo err >&2"])
        self.assertEqual((proc.stdout, proc.stderr), ("out\n", "err\n"))

    def test_run_shell_merges_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = shell.run_shell("echo out; echo err >&2; exit 2", Path(tmp), timeout=5)
        self.assertEqual(code, 2)
        self.assertIn("out", out)
        self.assertIn("err", out)

    def test_run_shell_base_replaces_the_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = shell.run_shell(
                'echo "$A-$B"', Path(tmp), timeout=5, env={"B": "2"}, base={"A": "1", "PATH": "/usr/bin:/bin"},
            )
        self.assertEqual(out.strip(), "1-2")


if __name__ == "__main__":
    unittest.main()
