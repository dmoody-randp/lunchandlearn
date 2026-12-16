"""Deterministic KPI score (SPEC section 7), 0-100 per contestant.

Points: check_passed 40 (only if the task has a check; otherwise the remaining
60 points are scaled proportionally to 100), status finished 10, efficiency 50
= turns 15 + tool_calls 10 + tool_errors 5 + tokens 10 + wall_clock 10.

Each efficiency component is relative (lower is better): the better contestant
gets full points and the other gets full * min(a,b)/max(a,b); equal values give
both full points. Only contestants whose status is "finished" take part in the
efficiency comparison; a non-finished contestant gets 0 efficiency points (a
sole finisher is compared with nobody and earns full efficiency points).
"""

SIDES = ("red", "blue")

W_CHECK = 40.0
W_FINISHED = 10.0
EFFICIENCY_WEIGHTS = (
    ("turns", 15.0),
    ("tool_calls", 10.0),
    ("tool_errors", 5.0),
    ("tokens", 10.0),
    ("wall_clock", 10.0),
)


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def metric(result, name):
    """Extract an efficiency metric value from a ContestantResult."""
    kpis = (result or {}).get("kpis") or {}
    if name == "tokens":
        return _num(kpis.get("input_tokens")) + _num(kpis.get("output_tokens"))
    if name == "wall_clock":
        return _num(kpis.get("wall_clock_s"))
    return _num(kpis.get(name))


def _ratio(mine, other):
    """Relative score in [0,1] for a lower-is-better metric."""
    if mine == other:
        return 1.0
    low, high = min(mine, other), max(mine, other)
    if mine == low:
        return 1.0
    return low / high


def compute(results, has_check):
    """Return {"scores": {side: float}, "breakdown": {side: {component: pts}}}."""
    scale = 1.0 if has_check else 100.0 / (100.0 - W_CHECK)
    finished = [s for s in SIDES if (results.get(s) or {}).get("status") == "finished"]

    breakdown = {s: {} for s in SIDES}
    for s in SIDES:
        res = results.get(s) or {}
        kpis = res.get("kpis") or {}
        b = breakdown[s]
        b["check"] = W_CHECK * scale if (has_check and kpis.get("check_passed") is True) else 0.0
        b["finished"] = W_FINISHED * scale if s in finished else 0.0
        for name, weight in EFFICIENCY_WEIGHTS:
            if s not in finished:
                b[name] = 0.0
            elif len(finished) == 1:
                b[name] = weight * scale
            else:
                other = "blue" if s == "red" else "red"
                b[name] = weight * scale * _ratio(metric(results[s], name), metric(results[other], name))

    scores = {s: round(min(100.0, sum(breakdown[s].values())), 2) for s in SIDES}
    return {"scores": scores,
            "breakdown": {s: {k: round(v, 2) for k, v in breakdown[s].items()} for s in SIDES}}


def kpi_score(results, has_check):
    """Convenience: just the {"red": x, "blue": y} scores."""
    return compute(results, has_check)["scores"]
