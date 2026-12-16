# backend/judge — blinded LLM judge + scoring (bolt B5)

Lambda `llm-arena-judge` (handler `judge.handler`, Python 3.12, stdlib + boto3).

| File | Purpose |
|---|---|
| `judge.py` | Handler. Builds the blinded prompt, calls Bedrock Converse on the configured judge model (all contestant text fenced in per-call nonce `<<<DATA-...>>>` delimiters and declared untrusted in the system prompt), parses strict JSON (first JSON object, robust; non-finite/bool scores rejected), one retry, 50/50 fallback, `single` / `both_orders`, decision rules, writes `matches/<id>/verdict.json`. |
| `blinding.py` | Random X/Y mapping via `secrets.choice`; `scrub()` removes catalog model keys, display names, Bedrock ids (and "Claude"/"Anthropic") from anything shown to the judge. |
| `kpi_score.py` | Deterministic 0-100 KPI score, SPEC §7. |
| `elo.py` | Elo math (K=32, initial 1500, draw=0.5). `backend/orchestrator/` ships its own identical copy (a test enforces byte identity); Terraform does not copy it. |
| `models.py` | Static model catalog (SPEC §4). `backend/orchestrator/` ships its own identical copy (same test). |

Event: `{"match_id", "task", "results": {"red","blue"}, "judge": {"model_key","mode"}}` → Verdict (SPEC §5).

## Interpretation notes (where SPEC §7 is open)

- **Efficiency comparison** only involves contestants whose status is `finished`; a non-finished
  contestant gets 0 efficiency points, and a *sole* finisher (nobody to compare against) gets full
  efficiency points. Tokens = input + output; wall clock = `wall_clock_s`.
- **No check** (`check_command` empty): the 60 non-check points are scaled by 100/60.
- **both_orders draw rule**: the two calls' own winners (mapped back to red/blue; a fallback call counts as `draw`)
  differ **and** `|total_red - total_blue| <= 2.0` → `draw`. Otherwise winner = higher total, `|diff| < 1.0` → `draw`.
  Call 2 swaps both the X/Y labels and the presentation order.
- The KPI cost column is intentionally **not** shown to the judge (it would reveal the model tier).
- A judge API error counts like a parse failure (one retry, then 50/50 fallback with a note in the rationale).
- **Time budget**: each Bedrock call has a 120 s read timeout (one SDK retry). A call (or the retry, or the
  second `both_orders` call) is only started if `context.get_remaining_time_in_millis()` covers the worst case
  of one call plus a reserve; otherwise that call falls back to the 50/50 rules above.
- `workspace.diff` is read with only `NoSuchKey` meaning "no changes recorded"; any other S3 error is raised.

## Tests

```
python3 -m pytest backend/judge backend/orchestrator -q
```
No network/AWS; Bedrock and S3 are faked.
