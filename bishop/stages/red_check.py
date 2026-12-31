"""Red check node: the new tests must fail before the change."""
from __future__ import annotations

import time

from bishop import gates, guards, prompts, speclint
from bishop.graph import Stop
from bishop.stages import gates as gate_stage


def _gate(f, ctx, name: str):
    for gate in gate_stage.project_gates(f, ctx):
        if gate.name != name and not gate.name.endswith(f":{name}"):
            continue
        if gate.only_if_glob and not gates.glob_exists(ctx.wt, gate.only_if_glob):
            continue
        return gate
    return None


def _run_gate(f, ctx, gate) -> tuple[dict, float]:
    gate_stage._ensure_needs(f, ctx, gate)
    start = time.time()
    entries = gates.run_commands(
        gate, gate.run, ctx.wt, gate_stage._env(ctx, gate, {}), lambda m: f._log(ctx.st, m), base=f.gate_base_env(),
    )
    return entries[-1], round(time.time() - start, 1)


def _integration_red(f, ctx) -> tuple[bool, str, float]:
    gate = _gate(f, ctx, "integration")
    if gate is None:
        return False, "", 0.0
    last, seconds = _run_gate(f, ctx, gate)
    if last["code"] == 0:
        return False, "", seconds
    infra = gates.infra_reason(last["tail"])
    if infra:
        return False, f"; the integration gate had an infrastructure failure: {infra}", seconds
    return True, guards.red_detail(last["tail"], "integration"), seconds


def _record(st, status: str, detail: str, seconds: float = 0.0) -> None:
    st.red_check = {"gate": "red check", "status": status, "detail": detail, "seconds": seconds}


def _retry(st, message: str) -> str:
    st.red_retries += 1
    st.tests_feedback = message
    return "not_red"


def _first_error(tail: str) -> str:
    for line in tail.splitlines():
        if "error" in line.lower():
            return line.strip()[:200]
    lines = [ln.strip() for ln in tail.splitlines() if ln.strip()]
    return lines[-1][:200] if lines else "no output"


def run(f, ctx) -> str:
    st = ctx.st
    strategy = st.plan.get("test_strategy", "behaviour_change")
    gate = _gate(f, ctx, "unit")
    if ctx.project.test_proof.mode == "off":
        _record(st, "skipped", "test proof is off")
        return "ok"
    levels = speclint.levels_present(st.plan.get("features", []))
    if gate is None:
        _record(st, "skipped", "no unit gate for this repo")
        return "ok"
    if strategy == "behaviour_change" and "unit" not in levels:
        _record(st, "skipped", "no @unit scenarios")
        return "ok"
    last, seconds = _run_gate(f, ctx, gate)
    failed = last["code"] != 0
    if strategy == "behaviour_change":
        if failed:
            _record(st, "pass", guards.red_detail(last["tail"]), seconds)
            return "ok"
        red, detail, more = _integration_red(f, ctx)
        seconds = round(seconds + more, 1)
        if red:
            _record(st, "pass", detail, seconds)
            return "ok"
        message = "the new tests pass before the change" + detail
        if st.red_retries < 1 and not detail:
            return _retry(st, "Your tests pass without the change, so they do not prove it. Make at least one fail now.")
        _record(st, "fail", message, seconds)
        if ctx.project.test_proof.mode == "require":
            raise Stop("needs_human", message)
        f._log(st, message)
        return "ok"
    if not failed:
        _record(st, "pass", "the existing and new tests pass before the refactor", seconds)
        return "ok"
    if st.red_retries < 1:
        return _retry(st, "The tests must keep passing for a refactor. Output tail:\n" + prompts.untrusted("test-output", last["tail"]))
    _record(st, "fail", last["tail"], seconds)
    raise Stop("needs_human", "the tests fail on the unchanged code: " + _first_error(last["tail"]))
