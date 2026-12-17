import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import improve
from bishop.config import Improve, load_config
from bishop.pipeline import Factory
from bishop.state import RunState
from tests.test_config import write_config

NOW = datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc)


def stop_state(detail: str = "", gates=None) -> RunState:
    st = RunState("o", "r", 1)
    st.node = "e2e-api"
    st.detail = detail
    st.gates = gates or []
    return st


def write_entries(workdir: Path, entries: list[dict]) -> None:
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / improve.FAILURES).write_text("\n".join(json.dumps(e) for e in entries) + "\n")


def entry(ref: str, days_ago: float = 0, sig: str = "s1") -> dict:
    return {
        "at": (NOW - timedelta(days=days_ago)).isoformat(timespec="seconds"), "ref": ref,
        "stage": "needs_human", "node": "n", "reason": "r", "excerpt": "", "run_folder": "/x", "sig": sig,
    }


def make_cfg(tmp: str, **kw) -> SimpleNamespace:
    return SimpleNamespace(workdir=Path(tmp), improve=Improve(enabled=True, harness_repo="o/h", **kw))


class SignatureTest(unittest.TestCase):
    def test_same_failure_same_signature(self):
        a = improve.signature("n", "e2e-api gate failed for lstbob/tsqr-a#12 at /w/runs/x", "", "/w")
        b = improve.signature("n", "e2e-api gate failed for lstbob/tsqr-b#99 at /w/runs/x", "", "/w")
        c = improve.signature("m", "e2e-api gate failed for lstbob/tsqr-a#12 at /w/runs/x", "", "/w")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_key_line(self):
        self.assertEqual(improve.key_line("fine\n  an error here\nanother failed"), "an error here")
        self.assertEqual(improve.key_line("fine"), "")


class RecordStopTest(unittest.TestCase):
    def test_skipped_stops(self):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            st = stop_state()
            now = NOW
            self.assertFalse(improve.record_stop(wd, st, "needs_human", "stopped by the user", wd, now))
            self.assertFalse(improve.record_stop(wd, st, "needs_human", "paused: x", wd, now))
            self.assertFalse(improve.record_stop(wd, st, "waiting", "r", wd, now))
            self.assertFalse((wd / improve.FAILURES).exists())

    def test_excerpt_from_gates_and_detail_wins(self):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            st = stop_state(gates=[{"code": 0, "tail": "ok"}, {"code": 1, "tail": "boom error"}])
            self.assertTrue(improve.record_stop(wd, st, "needs_human", "r", wd, NOW))
            self.assertIn("boom error", improve.load_failures(wd)[0]["excerpt"])
            st = stop_state(detail="own detail", gates=[{"code": 1, "tail": "boom error"}])
            improve.record_stop(wd, st, "failed", "r", wd, NOW, detail="explicit")
            improve.record_stop(wd, st, "failed", "r", wd, NOW)
            found = improve.load_failures(wd)
            self.assertEqual(found[1]["excerpt"], "explicit")
            self.assertEqual(found[2]["excerpt"], "own detail")


class DueTest(unittest.TestCase):
    def due(self, entries, records=None, **kw):
        with tempfile.TemporaryDirectory() as d:
            cfg = make_cfg(d, **kw)
            write_entries(cfg.workdir, entries)
            if records:
                improve.save_improvements(cfg.workdir, records)
            return improve.due(cfg, NOW)

    def three(self, refs=("o/a#1", "o/b#2", "o/a#3"), days_ago=0):
        return [entry(r, days_ago) for r in refs]

    def test_due_group(self):
        found = self.due(self.three())
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].refs, ["o/a#1", "o/a#3", "o/b#2"])

    def test_one_ref_not_due(self):
        self.assertEqual(self.due(self.three(("o/a#1",) * 3)), [])

    def test_old_entries_not_due(self):
        self.assertEqual(self.due(self.three(days_ago=30)), [])

    def test_open_not_due(self):
        self.assertEqual(self.due(self.three(), {"s1": {"status": "open", "updated_at": NOW.isoformat()}}), [])

    def test_no_fix_within_window(self):
        rec = {"s1": {"status": "no_fix", "updated_at": NOW.isoformat()}}
        self.assertEqual(self.due(self.three(), rec), [])

    def test_merged_filters_old_entries(self):
        later = (NOW + timedelta(hours=1)).isoformat()
        self.assertEqual(self.due(self.three(), {"s1": {"status": "merged", "updated_at": later}}), [])

    def test_attempts_exhausted(self):
        rec = {"s1": {"status": "failed", "attempts": 2, "updated_at": (NOW - timedelta(days=9)).isoformat()}}
        self.assertEqual(self.due(self.three(), rec), [])


class CheckPrsTest(unittest.TestCase):
    def test_merged_pr_notifies(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = make_cfg(d)
            improve.save_improvements(cfg.workdir, {"s1": {"status": "open", "repo": "o/h", "pr": 5, "title": "t"}})
            factory = SimpleNamespace(cfg=cfg, _log_plain=lambda m: None, now=lambda: NOW)
            with mock.patch("bishop.improve.gh.pr_state", return_value="MERGED"), \
                    mock.patch("bishop.improve.notify.send") as send:
                improve.check_prs(factory)
            self.assertEqual(improve.load_improvements(cfg.workdir)["s1"]["status"], "merged")
            self.assertEqual(send.call_args.args[1], "improve_merged")


class RunOneTest(unittest.TestCase):
    def factory(self, cfg, status="ok"):
        return SimpleNamespace(
            cfg=cfg, _log_plain=lambda m: None, now=lambda: NOW,
            usage_gate=lambda: SimpleNamespace(status=status), daily_budget_used=lambda: False,
        )

    def test_no_fix(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = make_cfg(d)
            group = improve.Group("s1", [entry("o/a#1"), entry("o/b#2")])
            data = {"decision": "no_fix", "reason": "product code", "target_repo": "", "title": "",
                    "cause": "", "plan": "", "files": []}
            with mock.patch("bishop.improve._candidates", return_value=["o/h"]), \
                    mock.patch("bishop.improve.gh.repo_visibility", return_value="PUBLIC"), \
                    mock.patch("bishop.improve.gitops.ensure_mirror", return_value=Path(d)), \
                    mock.patch("bishop.improve._call", return_value=SimpleNamespace(data=data, cost_usd=0.1)), \
                    mock.patch("bishop.improve.gh.create_issue") as create:
                rec = improve.run_one(self.factory(cfg), group, NOW)
            create.assert_not_called()
            self.assertEqual(rec["status"], "no_fix")
            self.assertEqual(improve.load_improvements(cfg.workdir)["s1"]["status"], "no_fix")

    def test_paused(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = make_cfg(d)
            group = improve.Group("s1", [entry("o/a#1")])
            with mock.patch("bishop.improve._call") as call:
                self.assertIsNone(improve.run_one(self.factory(cfg, "paused"), group, NOW))
            call.assert_not_called()


class ConfigTest(unittest.TestCase):
    def load(self, extra: str):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            from tests.test_config import MAIN
            return load_config(write_config(tmp, MAIN + extra))

    def test_enabled_needs_harness_repo(self):
        with self.assertRaises(ValueError):
            self.load("\n[improve]\nenabled = true\n")

    def test_parsed(self):
        cfg = self.load('\n[improve]\nenabled = true\nharness_repo = "o/h"\n[improve.verify]\n"o/h" = ["make test"]\n')
        self.assertEqual(cfg.improve.harness_repo, "o/h")
        self.assertEqual(cfg.improve.verify, {"o/h": ["make test"]})

    def test_notify_events(self):
        cfg = self.load('\n[notify]\non = ["improve_pr", "improve_merged"]\n')
        self.assertEqual(cfg.notify.on, ["improve_pr", "improve_merged"])

    def test_unknown_key(self):
        with self.assertRaises(ValueError):
            self.load("\n[improve]\nbogus = 1\n")


class PipelineRecordTest(unittest.TestCase):
    def test_record_failure_swallows_errors(self):
        factory = Factory(SimpleNamespace(workdir=Path("/w")), log=lambda m: None)
        st = RunState("o", "r", 1)
        with mock.patch("bishop.pipeline.improve.record_stop", side_effect=OSError("x")) as rec:
            factory._record_failure(st, "failed", "why", Path("/rd"), detail="d")
        self.assertEqual(rec.call_args.kwargs["detail"], "d")


class TargetsTest(unittest.TestCase):
    def test_private_source_keeps_only_non_public_targets(self):
        group = improve.Group("s1", [entry("o/a#1")])
        vis = {"o/a": "PRIVATE", "o/h": "PUBLIC", "o/p": "PRIVATE"}
        with mock.patch("bishop.improve.gh.repo_visibility", side_effect=lambda o, r: vis[f"{o}/{r}"]):
            self.assertEqual(improve._targets(["o/h", "o/p"], group), ["o/p"])

    def test_public_sources_keep_all_targets(self):
        group = improve.Group("s1", [entry("o/a#1")])
        with mock.patch("bishop.improve.gh.repo_visibility", return_value="PUBLIC"):
            self.assertEqual(improve._targets(["o/h", "o/p"], group), ["o/h", "o/p"])


if __name__ == "__main__":
    unittest.main()
