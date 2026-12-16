"""max_turns / timeout_s / max_tokens are enforced and map to status values."""

from __future__ import annotations

import time

from arena_harness import runner
from tests.conftest import make_task, tool_turn


def loop_script(n=50, **usage):
    return [{**tool_turn("list_dir", path="."), "usage": usage or {"input": 10, "output": 5}} for _ in range(n)]


def test_turn_limit(run):
    task = make_task(limits={"max_turns": 3, "timeout_s": 30, "max_tokens": 1_000_000})
    result, _ = run(task, loop_script())
    assert result["status"] == "turn_limit"
    assert result["kpis"]["turns"] == 3
    assert result["kpis"]["tool_calls"] == 3  # the 4th model call was never made
    assert result["error"] is None


def test_token_limit(run):
    task = make_task(limits={"max_turns": 50, "timeout_s": 30, "max_tokens": 1000})
    result, _ = run(task, loop_script(input=400, output=100))  # 500 tokens per turn
    assert result["status"] == "token_limit"
    assert result["kpis"]["turns"] == 2
    assert result["kpis"]["input_tokens"] == 800 and result["kpis"]["output_tokens"] == 200
    # tool call requested by the model in the turn that blew the budget was not executed
    assert result["kpis"]["tool_calls"] == 1


def test_final_answer_that_exceeds_budget_is_still_finished(run):
    task = make_task(limits={"max_turns": 5, "timeout_s": 30, "max_tokens": 100})
    result, _ = run(task, [{"text": "all done", "usage": {"input": 500, "output": 500}}])
    assert result["status"] == "finished"
    assert result["final_answer"] == "all done"


def test_timeout_between_steps(run):
    task = make_task(limits={"max_turns": 50, "timeout_s": 1, "max_tokens": 1_000_000})
    script = [tool_turn("run_shell", command="sleep 0.6") for _ in range(20)]
    start = time.monotonic()
    result, _ = run(task, script)
    assert result["status"] == "timeout"
    assert time.monotonic() - start < 10
    assert result["kpis"]["turns"] < 20


def test_timeout_during_a_slow_model_call(run, monkeypatch):
    monkeypatch.setattr(runner, "TIMEOUT_GRACE_S", 1.0)
    task = make_task(limits={"max_turns": 5, "timeout_s": 1, "max_tokens": 1_000_000})
    start = time.monotonic()
    result, _ = run(task, [{"text": "never arrives", "delay_s": 30}])
    assert result["status"] == "timeout"
    assert time.monotonic() - start < 15
    assert result["error"] is None


def test_tool_call_cannot_outlive_run_deadline(run):
    task = make_task(limits={"max_turns": 5, "timeout_s": 2, "max_tokens": 1_000_000})
    start = time.monotonic()
    result, _ = run(task, [tool_turn("run_shell", command="sleep 40"), {"text": "x"}])
    assert time.monotonic() - start < 15
    assert result["status"] in {"timeout", "finished"}
    assert result["kpis"]["tool_errors"] == 1  # the sleep was killed at the deadline, not after 40 s


def test_default_limits_apply_when_task_has_none(run):
    task = make_task()
    task.pop("limits")
    result, _ = run(task, [{"text": "hi"}])
    assert result["status"] == "finished"


def test_limit_status_precedence_first_one_wins(cfg):
    from arena_harness.run_state import Limits, RunState
    from tests.conftest import MemoryStorage

    state = RunState(
        match_id="m",
        side="red",
        model_key="ergo",
        limits=Limits(max_turns=1, timeout_s=100, max_tokens=10),
        storage=MemoryStorage(),
        prefix="p/",
    )
    state.begin_turn()
    state.add_usage(10, 0)
    assert state.check_limits(before_model_call=True) == "token_limit"
    assert state.check_limits(before_model_call=True) == "token_limit"  # sticky; turn_limit does not replace it
