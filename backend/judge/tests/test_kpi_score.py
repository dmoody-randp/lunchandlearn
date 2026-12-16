import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

import kpi_score as ks  # noqa: E402


def res(status="finished", check=True, turns=10, tool_calls=10, tool_errors=2,
        inp=1000, out=1000, wall=100.0):
    return {"status": status, "kpis": {
        "turns": turns, "tool_calls": tool_calls, "tool_errors": tool_errors,
        "input_tokens": inp, "output_tokens": out, "wall_clock_s": wall,
        "check_passed": check}}


def test_identical_results_tie_with_check_pass():
    s = ks.kpi_score({"red": res(), "blue": res()}, has_check=True)
    assert s == {"red": 100.0, "blue": 100.0}


def test_check_fail_loses_40_points():
    s = ks.kpi_score({"red": res(check=True), "blue": res(check=False)}, has_check=True)
    assert s["red"] == 100.0
    assert s["blue"] == 60.0


def test_check_missing_value_counts_as_fail():
    r = res()
    r["kpis"]["check_passed"] = None
    assert ks.kpi_score({"red": r, "blue": res()}, True)["red"] == 60.0


def test_relative_efficiency_formula_exact():
    better = res(turns=10, tool_calls=10, tool_errors=1, inp=500, out=500, wall=50.0)
    worse = res(turns=20, tool_calls=20, tool_errors=2, inp=1000, out=1000, wall=100.0)
    s = ks.compute({"red": better, "blue": worse}, True)
    assert s["scores"]["red"] == 100.0
    # blue: check 40 + finished 10 + 50 * 0.5 (every ratio is exactly 0.5)
    assert s["scores"]["blue"] == pytest.approx(75.0)
    assert s["breakdown"]["blue"]["turns"] == pytest.approx(7.5)
    assert s["breakdown"]["blue"]["tool_errors"] == pytest.approx(2.5)


def test_each_component_weight():
    a = res(turns=5)
    b = res(turns=10)  # only turns differ
    s = ks.compute({"red": a, "blue": b}, True)["breakdown"]
    assert s["red"]["turns"] == 15.0
    assert s["blue"]["turns"] == 7.5


def test_zero_vs_nonzero_tool_errors():
    s = ks.compute({"red": res(tool_errors=0), "blue": res(tool_errors=3)}, True)["breakdown"]
    assert s["red"]["tool_errors"] == 5.0
    assert s["blue"]["tool_errors"] == 0.0
    both_zero = ks.compute({"red": res(tool_errors=0), "blue": res(tool_errors=0)}, True)["breakdown"]
    assert both_zero["red"]["tool_errors"] == both_zero["blue"]["tool_errors"] == 5.0


def test_no_check_redistributes_proportionally():
    s = ks.kpi_score({"red": res(check=None), "blue": res(check=None)}, has_check=False)
    assert s == {"red": 100.0, "blue": 100.0}
    b = ks.compute({"red": res(), "blue": res()}, has_check=False)["breakdown"]["red"]
    assert b["check"] == 0.0
    assert b["finished"] == pytest.approx(10 * 100 / 60, abs=0.01)
    assert b["turns"] == pytest.approx(15 * 100 / 60, abs=0.01)


def test_no_check_ignores_check_passed_flag():
    s = ks.kpi_score({"red": res(check=True), "blue": res(check=False)}, has_check=False)
    assert s["red"] == s["blue"]


def test_no_check_relative_efficiency_scaled():
    a = res(turns=10)
    b = res(turns=20)
    bd = ks.compute({"red": a, "blue": b}, False)["breakdown"]
    assert bd["blue"]["turns"] == pytest.approx(15 * (100 / 60) * 0.5, abs=0.01)


@pytest.mark.parametrize("status", ["timeout", "turn_limit", "token_limit", "error"])
def test_non_finished_gets_no_finished_or_efficiency_points(status):
    s = ks.compute({"red": res(), "blue": res(status=status, check=True)}, True)
    blue = s["breakdown"]["blue"]
    assert blue["finished"] == 0.0
    assert all(blue[k] == 0.0 for k in ("turns", "tool_calls", "tool_errors", "tokens", "wall_clock"))
    assert s["scores"]["blue"] == 40.0  # check pass only
    assert s["scores"]["red"] == 100.0  # sole finisher is not penalised relative to a non-finisher


def test_both_non_finished():
    s = ks.kpi_score({"red": res(status="timeout", check=False), "blue": res(status="error", check=True)}, True)
    assert s == {"red": 0.0, "blue": 40.0}


def test_missing_kpis_and_result_tolerated():
    s = ks.kpi_score({"red": {"status": "error"}, "blue": None}, True)
    assert s == {"red": 0.0, "blue": 0.0}


def test_tokens_are_input_plus_output():
    a = res(inp=100, out=100)
    b = res(inp=300, out=100)  # 200 vs 400
    bd = ks.compute({"red": a, "blue": b}, True)["breakdown"]
    assert bd["blue"]["tokens"] == 5.0
