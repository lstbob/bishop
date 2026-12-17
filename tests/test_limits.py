import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import agent, cli, gh, graph, ledger, pipeline, state, usage
from bishop.config import Improve, Limits, Notify
from bishop.graph import Edge, Graph, Node, Stop
from bishop.pipeline import Circuit, Ctx, Factory
from bishop.state import RunState


def make_factory(workdir, **over):
    project = SimpleNamespace(owner="o", repos=["r"])
    cfg = SimpleNamespace(
        workdir=Path(workdir), max_parallel=2, trigger_label="bishop", executor="any",
        max_cost_usd_per_day=over.get("day", 150.0),
        max_consecutive_failures=over.get("failures", 3),
        limits=Limits(), notify=Notify(), improve=Improve(), projects=[project],
        trusted_labelers=[], publish_state=False, project_for=lambda owner, repo: project,
    )
    cfg.agent = SimpleNamespace(claude_bin="claude", keep_env=[], reuse_session=False)
    usage.save_snapshot(cfg.workdir, usage.Snapshot(datetime.now().astimezone().isoformat(), []))
    return Factory(cfg, log=lambda msg: None)


class ApproveLabelTests(unittest.TestCase):
    def test_label_approves_and_is_removed(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            reset = int(datetime.now().astimezone().timestamp()) + 3600
            usage.write_pause(Path(d), {"status": "paused", "resets_at": reset, "manual": False})
            with mock.patch.object(gh, "list_labeled", return_value=[(7, "t")]), \
                    mock.patch.object(gh, "issue_trust_facts", return_value=gh.TrustFacts("o", set(), "o")), \
                    mock.patch.object(gh, "edit_labels") as edit, \
                    mock.patch.object(gh, "comment") as comment:
                self.assertTrue(f._approve_by_label())
            edit.assert_called_once_with("o", "r", 7, [], ["bishop:approve"])
            self.assertIn("bishop approved", comment.call_args.args[3])
            self.assertEqual(f.usage_gate().status, "approved")

    def test_label_after_manual_pause_only_unpauses(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            usage.pause(Path(d), datetime.now().astimezone())
            with mock.patch.object(gh, "list_labeled", return_value=[(7, "t")]), \
                    mock.patch.object(gh, "issue_trust_facts", return_value=gh.TrustFacts("o", set(), "o")), \
                    mock.patch.object(gh, "edit_labels"), \
                    mock.patch.object(gh, "comment") as comment:
                self.assertTrue(f._approve_by_label())
            self.assertIn("usage pause stays active", comment.call_args.args[3])
            self.assertEqual(f.usage_gate().status, "ok")

    def test_no_label_keeps_the_pause(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            usage.pause(Path(d), datetime.now().astimezone())
            with mock.patch.object(gh, "list_labeled", return_value=[]):
                self.assertFalse(f._approve_by_label())
            self.assertEqual(f.usage_gate().status, "paused")


class LedgerTests(unittest.TestCase):
    def test_append_spent_summary(self):
        with tempfile.TemporaryDirectory() as d:
            wd = Path(d)
            today = datetime.now().isoformat(timespec="seconds")
            ledger.append(wd, {"at": today, "ref": "o/r#1", "role": "spec", "model": "m", "cost_usd": 1.5})
            ledger.append(wd, {"at": today, "ref": "o/r#2", "role": "spec", "model": "m", "cost_usd": 0.5})
            ledger.append(wd, {"at": "2000-01-01T10:00:00", "ref": "o/r#1", "role": "x", "model": "m", "cost_usd": 4})
            with (wd / "ledger.jsonl").open("a") as h:
                h.write("not json\n")
            self.assertEqual(ledger.spent(wd, date.today()), 2.0)
            self.assertEqual(ledger.spent(wd, date(2000, 1, 1)), 4.0)
            s = ledger.summary(wd)
            self.assertEqual((s["today"], s["total"]), (2.0, 6.0))
            self.assertEqual(s["by_ref"], {"o/r#1": 5.5, "o/r#2": 0.5})

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ledger.spent(Path(d), date.today()), 0)
            self.assertEqual(ledger.summary(Path(d))["total"], 0)


class CallTests(unittest.TestCase):
    def ctx(self, d):
        return SimpleNamespace(prepared=True, st=RunState("o", "r", 7), rd=Path(d), wt=Path(d), writable=lambda: {})

    def call(self, f, ctx):
        with mock.patch.object(pipeline.prompts, "render", return_value="p"), \
                mock.patch.object(f, "values", return_value={}):
            return f.call(ctx, role="spec", model="m", prompt="x", schema={}, log_name="l", read_only=True)

    def test_daily_budget_waits(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d, day=1.0)
            ledger.append(Path(d), {
                "at": datetime.now().isoformat(timespec="seconds"), "ref": "o/r#1",
                "role": "a", "model": "m", "cost_usd": 1.0,
            })
            with mock.patch.object(agent, "call") as fake:
                with self.assertRaises(Stop) as raised:
                    self.call(f, self.ctx(d))
            fake.assert_not_called()
            self.assertEqual(raised.exception.stage, "waiting")
            self.assertIn("$1.00", raised.exception.reason)

    def test_manual_pause_waits_without_a_call(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            usage.pause(Path(d), datetime.now().astimezone())
            with mock.patch.object(agent, "call") as fake:
                with self.assertRaises(Stop) as raised:
                    self.call(f, self.ctx(d))
            fake.assert_not_called()
            self.assertEqual(raised.exception.stage, "waiting")
            self.assertEqual(raised.exception.reason, "paused: paused by the user")

    def test_stop_flag_stops_before_a_call(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            (Path(d) / "stop-requested").write_text("x")
            with mock.patch.object(agent, "call") as fake:
                with self.assertRaises(Stop) as raised:
                    self.call(f, self.ctx(d))
            fake.assert_not_called()
            self.assertEqual((raised.exception.stage, raised.exception.reason), ("needs_human", "stopped by the user"))

    def test_call_appends_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            result = agent.AgentResult({}, "", 0.25, "", {})
            with mock.patch.object(agent, "call", return_value=result):
                self.call(f, self.ctx(d))
            self.assertEqual(ledger.summary(Path(d))["by_ref"], {"o/r#7": 0.25})

    def test_call_runs_prepare_before_the_agent(self):
        from bishop.stages import workspace

        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            ctx = self.ctx(d)
            order = []
            result = agent.AgentResult({}, "", 0.0, "", {})
            with mock.patch.object(workspace, "prepare", side_effect=lambda *a: order.append("prepare")), \
                    mock.patch.object(agent, "call", side_effect=lambda **kw: order.append("agent") or result):
                self.call(f, ctx)
            self.assertEqual(order, ["prepare", "agent"])


class WallClockTests(unittest.TestCase):
    def test_stop_over_limit(self):
        ticks = iter([100.0, 100.0 + 70 * 60])
        g = Graph([Node("a", lambda f, c: None, "script"), Node("b", lambda f, c: None, "script")],
                  [Edge("a", "ok", "b"), Edge("b", "ok", "END")], "a")
        f = SimpleNamespace(cfg=SimpleNamespace(limits=SimpleNamespace(max_node_visits=12, max_run_minutes=60)))
        with tempfile.TemporaryDirectory() as d:
            ctx = SimpleNamespace(st=RunState("o", "r", 1), rd=Path(d), entered_at=100.0)
            with mock.patch.object(graph, "clock", side_effect=lambda: next(ticks)):
                with self.assertRaisesRegex(Stop, "the run used 70 minutes, above the limit of 60") as raised:
                    g.run(f, ctx)
            self.assertEqual(raised.exception.stage, "needs_human")

    def test_active_seconds_count(self):
        ticks = iter([0.0, 0.0])
        g = Graph([Node("a", lambda f, c: None, "script")], [Edge("a", "ok", "END")], "a")
        f = SimpleNamespace(cfg=SimpleNamespace(limits=SimpleNamespace(max_node_visits=12, max_run_minutes=1)))
        with tempfile.TemporaryDirectory() as d:
            st = RunState("o", "r", 1)
            st.active_seconds = 61
            ctx = SimpleNamespace(st=st, rd=Path(d), entered_at=0.0)
            with mock.patch.object(graph, "clock", side_effect=lambda: next(ticks)):
                with self.assertRaises(Stop):
                    g.run(f, ctx)

    def test_run_issue_saves_elapsed(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            f.cfg.project_for = lambda o, r: SimpleNamespace(e2e=None)
            ticks = iter([10.0, 25.0])
            with mock.patch.object(graph, "clock", side_effect=lambda: next(ticks)), \
                    mock.patch.object(pipeline.gh, "get_issue", side_effect=RuntimeError("x")), \
                    mock.patch.object(f, "_handle_failure"):
                st = f.run_issue("o", "r", 1)
            self.assertEqual(st.active_seconds, 15.0)
            self.assertTrue(st.started_at)
            self.assertEqual(state.load(state.run_dir(Path(d), "o", "r", 1)).active_seconds, 15.0)


def st_of(stage):
    return RunState("o", "r", 1, stage=stage)


class CircuitTests(unittest.TestCase):
    def watch(self, f, batches, **kw):
        it = iter(batches)

        def fake_many(refs, **_):
            return next(it)[: len(refs)]

        with mock.patch.object(gh, "list_labeled", return_value=[(1, "a"), (2, "b")]), \
                mock.patch.object(f, "run_many", side_effect=fake_many), \
                mock.patch.object(f, "_drop_trigger"), \
                mock.patch.object(pipeline.time, "sleep"):
            return f.watch(1, False, **kw)

    def test_counts_across_batches_and_resets(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d, failures=3)
            batches = [
                [st_of("failed"), st_of("waiting")],
                [st_of("done"), st_of("needs_human")],
                [st_of("failed"), None],
                [st_of("failed"), st_of("failed")],
            ]
            ok = self.watch(f, batches)
            self.assertFalse(ok)
            text = (Path(d) / "circuit-open").read_text()
            self.assertIn("circuit open: 3 runs in a row failed or stopped", text)
            self.assertIn("o/r#1", text)

    def test_start_refused_and_reset(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            (Path(d) / "circuit-open").write_text("circuit open: x\n")
            with mock.patch.object(f, "run_many") as many:
                self.assertFalse(f.watch(1, True))
            many.assert_not_called()
            with mock.patch.object(gh, "list_labeled", return_value=[]):
                self.assertTrue(f.watch(1, True, reset_circuit=True))
            self.assertFalse((Path(d) / "circuit-open").exists())

    def test_cmd_watch_exit_code(self):
        args = SimpleNamespace(interval=1, once=True, complexity=None, reset_circuit=False, for_minutes=0)
        with mock.patch.object(cli.tokencheck, "too_wide", return_value=[]):
            with mock.patch.object(pipeline.Factory, "watch", return_value=False):
                self.assertEqual(cli.cmd_watch(SimpleNamespace(), args), 3)
            with mock.patch.object(pipeline.Factory, "watch", return_value=True):
                self.assertEqual(cli.cmd_watch(SimpleNamespace(), args), 0)

    def test_should_start_skips(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            with mock.patch.object(f, "run_issue") as run:
                got = f.run_many([("o", "r", 1)], should_start=lambda: False)
            run.assert_not_called()
            self.assertEqual([r.stage for r in got], ["not_started"])

    def test_daily_budget_blocks_batch(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d, day=1.0)
            ledger.append(Path(d), {
                "at": datetime.now().isoformat(timespec="seconds"), "ref": "o/r#1",
                "role": "a", "model": "m", "cost_usd": 2.0,
            })
            with mock.patch.object(f, "run_many") as many:
                self.assertTrue(f.watch(1, True))
            many.assert_not_called()

    def test_circuit_off(self):
        c = Circuit(0)
        for _ in range(5):
            c.record("x", None)
        self.assertFalse(c.tripped)


def _not_retry(owner, repo, label):
    return [] if label == pipeline.RETRY_LABEL else [(1, "a")]


class TerminalLabelTests(unittest.TestCase):
    def test_trigger_label_removed(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            with mock.patch.object(gh, "list_labeled", side_effect=_not_retry), \
                    mock.patch.object(f, "run_many", return_value=[st_of("needs_human")]), \
                    mock.patch.object(gh, "issue_labels", return_value=["bishop"]), \
                    mock.patch.object(gh, "edit_labels") as edit:
                f.watch(1, True)
            edit.assert_called_once_with("o", "r", 1, [], ["bishop"])

    def test_no_removal_when_label_gone_or_not_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d)
            for stage, labels in (("done", []), ("waiting", ["bishop"])):
                with mock.patch.object(gh, "list_labeled", side_effect=_not_retry), \
                        mock.patch.object(f, "run_many", return_value=[st_of(stage)]), \
                        mock.patch.object(gh, "issue_labels", return_value=labels), \
                        mock.patch.object(gh, "edit_labels") as edit:
                    f.watch(1, True)
                edit.assert_not_called()


class CostCliTests(unittest.TestCase):
    def test_prints_summary(self):
        with tempfile.TemporaryDirectory() as d:
            ledger.append(Path(d), {"at": "2000-01-01T00:00:00", "ref": "o/r#1", "cost_usd": 2})
            ledger.append(Path(d), {"at": "2000-01-01T00:00:00", "ref": "o/r#2", "cost_usd": 3})
            with mock.patch("builtins.print") as out:
                cli.cmd_cost(SimpleNamespace(workdir=Path(d)), SimpleNamespace(by=None))
            lines = [c.args[0] for c in out.call_args_list]
            self.assertEqual(lines[0], "today $0.00  total $5.00")
            self.assertTrue(lines[1].splitlines()[1].startswith("o/r#2"))


if __name__ == "__main__":
    unittest.main()
