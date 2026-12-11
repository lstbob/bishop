import json
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from bishop import agent, usage

NOW = datetime(2026, 11, 29, 10, 0).astimezone()
EVENT = {
    "type": "rate_limit_event",
    "rate_limit_info": {
        "status": "allowed", "resetsAt": 1795986000, "rateLimitType": "five_hour",
        "unifiedWindows": {
            "five_hour": {"utilization": 0.07, "resetsAt": 1795986000, "status": "allowed"},
            "seven_day": {"utilization": 0.09, "resetsAt": 1796126400, "status": "allowed"},
        },
    },
}


def stream(*events):
    return "noise line\n" + "\n".join(json.dumps(e) for e in events) + "\n{broken json\n"


def snap(*pairs):
    return usage.Snapshot("2026-11-29T10:00:00", [usage.Window(n, u, 0) for n, u in pairs])


class ParseTests(unittest.TestCase):
    def test_parse_stream_reads_windows_and_ignores_noise(self):
        parsed = usage.parse_stream(stream({"type": "system"}, EVENT, {"type": "result"}))
        self.assertEqual([(w.name, w.utilization, w.resets_at) for w in parsed.windows], [
            ("five_hour", 0.07, 1795986000), ("seven_day", 0.09, 1796126400),
        ])

    def test_parse_stream_without_event(self):
        self.assertIsNone(usage.parse_stream("hello\n{\"type\": \"result\"}\n"))

    def test_highest(self):
        self.assertEqual(snap(("five_hour", 0.1), ("seven_day", 0.4)).highest().name, "seven_day")
        self.assertIsNone(usage.Snapshot("x", []).highest())

    def test_label(self):
        self.assertEqual(usage.label("five_hour"), "5-hour")
        self.assertEqual(usage.label("seven_day"), "7-day")
        self.assertEqual(usage.label("opus"), "opus")

    def test_save_load_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            original = snap(("five_hour", 0.25))
            usage.save_snapshot(Path(d), original)
            self.assertEqual(usage.load_snapshot(Path(d)), original)
            self.assertIsNone(usage.load_snapshot(Path(d) / "missing"))

    def test_age_minutes(self):
        old = usage.Snapshot((NOW - timedelta(minutes=12)).isoformat(), [])
        self.assertAlmostEqual(usage.age_minutes(old, NOW), 12, places=1)


class ExpiredWindowTests(unittest.TestCase):
    NOW = datetime(2026, 12, 11, 18, 0).astimezone()

    def snap(self, *resets):
        return usage.Snapshot(self.NOW.isoformat(), [usage.Window("five_hour", 0.1, r) for r in resets])

    def test_none_is_not_expired(self):
        self.assertFalse(usage.has_expired_window(None, self.NOW))

    def test_no_windows_is_not_expired(self):
        self.assertFalse(usage.has_expired_window(self.snap(), self.NOW))

    def test_window_without_reset_time_is_not_expired(self):
        self.assertFalse(usage.has_expired_window(self.snap(0), self.NOW))

    def test_future_reset_is_not_expired(self):
        self.assertFalse(usage.has_expired_window(self.snap(int(self.NOW.timestamp()) + 3600), self.NOW))

    def test_past_reset_is_expired(self):
        self.assertTrue(usage.has_expired_window(self.snap(int(self.NOW.timestamp())), self.NOW))


class EvaluateTests(unittest.TestCase):
    def gate(self, d, s, now=NOW):
        return usage.evaluate(Path(d), s, 0.70, 0.60, now)

    def test_ok(self):
        with tempfile.TemporaryDirectory() as d:
            gate = self.gate(d, snap(("five_hour", 0.07)))
            self.assertEqual(gate.status, "ok")
            self.assertEqual(gate.reason, "Claude usage is at 7% of the 5-hour limit")

    def test_no_data(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.gate(d, None).reason, "no usage data")

    def test_warn(self):
        with tempfile.TemporaryDirectory() as d:
            gate = self.gate(d, snap(("seven_day", 0.65)))
            self.assertEqual(gate.status, "warn")
            self.assertEqual(
                gate.reason, "Claude usage is at 65% of the 7-day limit (warning at 60%, pause at 70%)"
            )

    def test_paused(self):
        with tempfile.TemporaryDirectory() as d:
            gate = self.gate(d, snap(("five_hour", 0.71)))
            self.assertEqual(gate.status, "paused")
            self.assertEqual(
                gate.reason, "Claude usage is at 71% of the 5-hour limit (bishop pauses at 70%)"
            )

    def test_window_after_its_reset_does_not_pause(self):
        past = int((NOW - timedelta(minutes=5)).timestamp())
        with tempfile.TemporaryDirectory() as d:
            s = usage.Snapshot("2026-11-29T05:00:00", [usage.Window("five_hour", 0.70, past)])
            gate = self.gate(d, s)
        self.assertEqual(gate.status, "ok")

    def test_window_before_its_reset_still_pauses(self):
        future = int((NOW + timedelta(minutes=5)).timestamp())
        with tempfile.TemporaryDirectory() as d:
            s = usage.Snapshot("2026-11-29T09:00:00", [usage.Window("five_hour", 0.70, future)])
            gate = self.gate(d, s)
        self.assertEqual(gate.status, "paused")

    def test_manual_pause_wins_after_the_reset(self):
        past = int((NOW - timedelta(minutes=5)).timestamp())
        with tempfile.TemporaryDirectory() as d:
            usage.pause(Path(d), NOW)
            s = usage.Snapshot("2026-11-29T05:00:00", [usage.Window("five_hour", 0.70, past)])
            gate = self.gate(d, s)
        self.assertEqual((gate.status, gate.reason), ("paused", "paused by the user"))

    def test_manual_pause_wins(self):
        with tempfile.TemporaryDirectory() as d:
            usage.pause(Path(d), NOW)
            gate = self.gate(d, snap(("five_hour", 0.01)))
            self.assertEqual((gate.status, gate.reason), ("paused", "paused by the user"))

    def test_approved_until_future(self):
        with tempfile.TemporaryDirectory() as d:
            until = usage.approve(Path(d), NOW)
            gate = self.gate(d, snap(("five_hour", 0.9)))
            self.assertEqual(gate.status, "approved")
            self.assertEqual(gate.reason, f"approved until {until:%H:%M}")

    def test_expired_approval(self):
        with tempfile.TemporaryDirectory() as d:
            usage.approve(Path(d), NOW)
            gate = self.gate(d, snap(("five_hour", 0.9)), NOW + timedelta(hours=6))
            self.assertEqual(gate.status, "paused")
            self.assertNotIn("approved_until", usage.read_pause(Path(d)))

    def test_changed_and_previous(self):
        with tempfile.TemporaryDirectory() as d:
            first = self.gate(d, snap(("five_hour", 0.1)))
            self.assertEqual((first.changed, first.previous), (True, ""))
            same = self.gate(d, snap(("five_hour", 0.2)), NOW + timedelta(minutes=1))
            self.assertEqual((same.changed, same.previous), (False, "ok"))
            since = usage.read_pause(Path(d))["since"]
            paused = self.gate(d, snap(("five_hour", 0.8)), NOW + timedelta(minutes=2))
            self.assertEqual((paused.changed, paused.previous), (True, "ok"))
            self.assertNotEqual(usage.read_pause(Path(d))["since"], since)

    def test_keeps_notified_refs(self):
        with tempfile.TemporaryDirectory() as d:
            usage.write_pause(Path(d), {"status": "paused", "notified_refs": ["o/r#1"]})
            self.gate(d, snap(("five_hour", 0.8)))
            self.assertEqual(usage.read_pause(Path(d))["notified_refs"], ["o/r#1"])


class ApproveTests(unittest.TestCase):
    def test_approve_after_manual_pause_keeps_the_usage_gate(self):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            now = datetime.now().astimezone()
            usage.pause(wd, now)
            self.assertIsNone(usage.approve(wd, now))
            data = usage.read_pause(wd)
            self.assertFalse(data["manual"])
            self.assertNotIn("approved_until", data)
            snap = usage.Snapshot(now.isoformat(), [usage.Window("five_hour", 0.75, 0)])
            self.assertEqual(usage.evaluate(wd, snap, 0.70, 0.60, now).status, "paused")

    def test_approve_until_window_reset(self):
        with tempfile.TemporaryDirectory() as d:
            reset = int((NOW + timedelta(hours=2)).timestamp())
            usage.write_pause(Path(d), {"status": "paused", "resets_at": reset, "manual": False})
            until = usage.approve(Path(d), NOW)
            self.assertEqual(int(until.timestamp()), reset)
            data = usage.read_pause(Path(d))
            self.assertEqual((data["status"], data["manual"]), ("approved", False))

    def test_approve_without_reset_adds_five_hours(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(usage.approve(Path(d), NOW), NOW + timedelta(hours=5))

    def test_read_pause_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "pause.json").write_text("nope")
            self.assertEqual(usage.read_pause(Path(d)), {})


class ParseOutputTests(unittest.TestCase):
    def test_result_and_snapshot(self):
        result = {"type": "result", "is_error": False, "structured_output": {"ok": True}}
        raw, parsed = agent.parse_output(stream(EVENT, result))
        self.assertEqual(raw, result)
        self.assertEqual(len(parsed.windows), 2)

    def test_no_result_line(self):
        raw, parsed = agent.parse_output(stream(EVENT))
        self.assertIsNone(raw)
        self.assertIsNotNone(parsed)

    def test_usage_limit_found_in_stream_json(self):
        error = {"type": "result", "is_error": True, "result": "You've hit your 5-hour limit · resets 9:40pm"}
        for ensure_ascii in (True, False):
            text = stream(EVENT) + json.dumps(error, ensure_ascii=ensure_ascii)
            found = agent.find_usage_limit([text], 60, NOW)
            self.assertEqual(found.kind, "5-hour")
        self.assertIsNone(agent.find_usage_limit([stream(EVENT)], 60, NOW))


class ProbeTests(unittest.TestCase):
    def test_probe_creates_missing_cwd(self):
        run = mock.Mock(return_value=SimpleNamespace(stdout=json.dumps(EVENT), stderr="", returncode=0))
        lines = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(usage.subprocess, "run", run):
            cwd = Path(d) / "new" / "work"
            snap = usage.probe("claude", cwd, log=lines.append)
            self.assertTrue(cwd.is_dir())
        self.assertIsNotNone(snap)
        self.assertEqual(lines, [])

    def test_probe_logs_exception(self):
        run = mock.Mock(side_effect=FileNotFoundError("claude"))
        lines = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(usage.subprocess, "run", run):
            snap = usage.probe("claude", Path(d), log=lines.append)
        self.assertIsNone(snap)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("usage probe failed: FileNotFoundError"))

    def test_probe_logs_missing_event(self):
        run = mock.Mock(return_value=SimpleNamespace(stdout="", stderr="Invalid API key", returncode=1))
        lines = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(usage.subprocess, "run", run):
            snap = usage.probe("claude", Path(d), log=lines.append)
        self.assertIsNone(snap)
        self.assertEqual(len(lines), 1)
        self.assertIn("exit 1", lines[0])
        self.assertIn("Invalid API key", lines[0])

    def test_probe_without_log_is_silent(self):
        run = mock.Mock(return_value=SimpleNamespace(stdout="", stderr="Invalid API key", returncode=1))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(usage.subprocess, "run", run):
            self.assertIsNone(usage.probe("claude", Path(d)))


class UpdatePauseTests(unittest.TestCase):
    def test_update_keeps_a_flag_that_another_writer_set(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            usage.update_pause(w, lambda data: data.update({"status": "ok"}))
            usage.update_pause(w, lambda data: data.update({"manual": True}))
            data = usage.update_pause(w, lambda data: data.setdefault("notified_refs", []).append("o/r#1"))
            self.assertEqual(data["manual"], True)
            self.assertEqual(data["status"], "ok")
            self.assertEqual(usage.read_pause(w)["notified_refs"], ["o/r#1"])
            self.assertTrue((w / "pause.lock").exists())

    def test_evaluate_and_approve_do_not_deadlock_and_keep_refs(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            usage.update_pause(w, lambda data: data.update({"notified_refs": ["o/r#1"]}))
            usage.evaluate(w, None, 0.95, 0.8, NOW)
            usage.pause(w, NOW)
            usage.approve(w, NOW)
            self.assertEqual(usage.read_pause(w)["notified_refs"], ["o/r#1"])


class IsOldTests(unittest.TestCase):
    def snap(self, minutes):
        return usage.Snapshot((NOW - timedelta(minutes=minutes)).isoformat(), [])

    def test_missing_reading_is_old(self):
        self.assertTrue(usage.is_old(None, NOW, 30))

    def test_reading_below_the_limit_is_not_old(self):
        self.assertFalse(usage.is_old(self.snap(29), NOW, 30))

    def test_reading_at_the_limit_is_old(self):
        self.assertTrue(usage.is_old(self.snap(30), NOW, 30))
        self.assertTrue(usage.is_old(self.snap(90), NOW, 30))


if __name__ == "__main__":
    unittest.main()
