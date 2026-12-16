#!/usr/bin/env python3
"""End-to-end smoke test against a LIVE deployment (CloudFront URL).

Real browser flow, over HTTP only (stdlib urllib; boto3 only to mint the link):
  1. mint a short-TTL magic link (backend/auth/mint_magic_link.py logic; the token is never printed)
  2. CloudFront serves the SPA at / and at an extension-less SPA path; /api/health passes through
  3. unauthenticated API call -> 401; redeem the token from the URL fragment -> bearer session
  4. GET models / tasks / leaderboard; create a tiny cheap task (low limits, auto check command)
  5. POST /api/matches with two cheap Bedrock models, poll to completion
  6. assert verdict, KPIs, transcripts (both sides), Elo update (match.elo_delta + leaderboard)
  7. (d) /api/auth/redeem throttling: a burst of bad redeems must produce at least one 429

Usage:
  python scripts/smoke_test.py --base-url https://dxxxx.cloudfront.net \
      [--red nova-2-lite --blue haiku-5-5 --judge haiku-5-5] [--no-throttle-check]
Exit 0 only if every assertion passed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend", "auth"))

CHECK_COMMAND = "test \"$(tr -d '[:space:]' < answer.txt)\" = 4"
TASK = {
    "name": "smoke: write the answer file",
    "type": "coding",
    "difficulty": "easy",
    "prompt": (
        "The workspace contains notes.txt. Read it, then create a file named answer.txt in the "
        "workspace containing only the sum it asks for (digits only). Then reply 'done'."
    ),
    "tools": ["files", "shell"],
    "check_command": CHECK_COMMAND,
    "rubric": "Did the contestant create answer.txt containing exactly 4 and finish quickly with few turns?",
    "limits": {"max_turns": 8, "timeout_s": 240, "max_tokens": 60000},
    "workspace_files": {"notes.txt": "Please compute 2 + 2 and write the result into answer.txt.\n"},
}

failures: list[str] = []


def _load_known_phases() -> set[str] | None:
    """The harness's progress phases, from the golden fixture shared with the harness + frontend contract tests."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "harness", "tests", "fixtures", "progress_phases.json")
    try:
        with open(path) as fh:
            return set(json.load(fh)["phases"])
    except (OSError, ValueError, KeyError) as exc:
        print(f"INFO  phase contract fixture not available ({exc}); skipping the progress phase check")
        return None


KNOWN_PHASES = _load_known_phases()


def check(cond: bool, label: str, detail: str = "") -> bool:
    print(("PASS  " if cond else "FAIL  ") + label + (f"  [{detail}]" if detail else ""))
    if not cond:
        failures.append(label)
    return cond


def http(method, url, body=None, headers=None, timeout=60):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def jhttp(method, url, body=None, session=None, timeout=60):
    headers = {"Authorization": f"Bearer {session}"} if session else {}
    status, hdrs, raw = http(method, url, body, headers, timeout)
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, raw.decode("utf-8", "replace")[:300]


def mint_token(region: str, ttl_hours: float = 0.5, max_uses: int = 10) -> str:
    import boto3
    import mint_magic_link

    client = boto3.client("dynamodb", region_name=region)
    link = mint_magic_link.mint(client, "https://placeholder.invalid", ttl_hours, max_uses)
    return link.split("token=", 1)[1]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--region", default="us-east-1")
    ap.add_argument("--red", default="nova-2-lite")
    ap.add_argument("--blue", default="haiku-5-5")
    ap.add_argument("--judge", default="haiku-5-5")
    ap.add_argument("--judge-mode", default="single")
    ap.add_argument("--timeout-s", type=int, default=900)
    ap.add_argument("--no-throttle-check", action="store_true")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")

    # 2. static site + SPA route + API passthrough
    s, h, body = http("GET", base + "/")
    check(s == 200 and b"<div id=\"root\"" in body, "GET / returns the app HTML", f"status={s}")
    m = re.search(rb'src="\./(assets/[^"]+\.js)"', body)
    check(m is not None, "index.html references a hashed JS asset")
    if m:
        s2, h2, b2 = http("GET", f"{base}/{m.group(1).decode()}")
        check(s2 == 200 and "javascript" in h2.get("Content-Type", h2.get("content-type", "")),
              "JS asset served with javascript content-type", f"status={s2}")
    # The SPA fallback must not swallow missing assets: a typo'd/stale asset URL has to fail loudly, not be HTML 200.
    s3, h3, _ = http("GET", base + "/assets/does-not-exist.js")
    ctype3 = h3.get("Content-Type", h3.get("content-type", ""))
    check(not (s3 == 200 and "text/html" in ctype3), "missing /assets/*.js is NOT served as HTML 200 (no SPA fallback)",
          f"status={s3} content-type={ctype3}")
    s, h, body = http("GET", base + "/arena")
    check(s == 200 and b"<div id=\"root\"" in body, "SPA route /arena returns the app HTML", f"status={s}")
    s, payload = jhttp("GET", base + "/api/health")
    check(s == 200 and payload == {"ok": True}, "GET /api/health through CloudFront", f"status={s}")
    s, payload = jhttp("GET", base + "/api/models")
    check(s == 401, "unauthenticated /api/models is rejected (401)", f"status={s}")
    s, payload = jhttp("GET", base + "/api/nope-not-a-route")
    check(s in (401, 404) and not isinstance(payload, str), "unknown /api path is NOT rewritten to HTML", f"status={s}")

    # 3. magic link -> redeem (token travels in the body, exactly like the SPA does)
    token = mint_token(args.region)
    print("minted a short-TTL magic link (30 min, 10 uses); token not printed")
    s, payload = jhttp("POST", base + "/api/auth/redeem", {"token": token})
    session = payload.get("session") if isinstance(payload, dict) else None
    check(s == 200 and bool(session), "POST /api/auth/redeem returns a session", f"status={s}")
    if not session:
        return 1
    check(bool(payload.get("expires_at")), "redeem response has expires_at", str(payload.get("expires_at")))
    s, _ = jhttp("POST", base + "/api/auth/redeem", {"token": "not-a-real-token"})
    check(s == 401, "redeem with an invalid token -> 401", f"status={s}")

    # 4. read endpoints
    s, models = jhttp("GET", base + "/api/models", session=session)
    keys = [x["model_key"] for x in models] if s == 200 else []
    check(s == 200 and {args.red, args.blue, args.judge} <= set(keys), "GET /api/models lists the catalog", f"{len(keys)} models")
    s, tasks = jhttp("GET", base + "/api/tasks", session=session)
    seed_ids = sorted(t["task_id"] for t in tasks if t.get("created_by") == "seed") if s == 200 else []
    check(s == 200 and len(seed_ids) >= 6, "GET /api/tasks lists the 6 seed tasks", f"seed={seed_ids}")
    s, board0 = jhttp("GET", base + "/api/leaderboard", session=session)
    check(s == 200 and isinstance(board0, list) and board0, "GET /api/leaderboard", f"status={s}")
    elo0 = {r["model_key"]: r.get("elo") for r in board0} if s == 200 and isinstance(board0, list) else {}
    s, one = jhttp("GET", base + f"/api/tasks/{seed_ids[0]}" if seed_ids else base + "/api/tasks/none", session=session)
    check(s == 200 and one.get("task_id") == (seed_ids[0] if seed_ids else None), "GET /api/tasks/{id}")

    # 5. create a cheap task (also exercises the workspace zip path) and run a real match
    existing = [t for t in tasks if t.get("name") == TASK["name"] and t.get("created_by") != "seed"]
    if existing:
        task = existing[0]
        print(f"reusing smoke task {task['task_id']} (created by a previous run)")
    else:
        s, task = jhttp("POST", base + "/api/tasks", TASK, session=session)
        check(s == 201 and task.get("task_id"), "POST /api/tasks creates the smoke task", f"status={s}")
        if s != 201:
            return 1
    tid = task["task_id"]
    s, match = jhttp("POST", base + "/api/matches", {
        "task_id": tid, "red": args.red, "blue": args.blue,
        "judge_model_key": args.judge, "judge_mode": args.judge_mode}, session=session)
    check(s == 201 and match.get("match_id"), "POST /api/matches creates a match", f"status={s}")
    if s != 201:
        return 1
    mid = match["match_id"]
    print(f"match {mid}: {args.red} vs {args.blue}, judge {args.judge}/{args.judge_mode}, task {tid}")

    # (c) transcript/progress for keys that do not exist yet must be a clean "not yet"
    s, tr = jhttp("GET", base + f"/api/matches/{mid}/transcript/red", session=session)
    check(s == 200 and isinstance(tr, list), "(c) transcript before it exists -> 200 [] (NoSuchKey, not 403)", f"status={s}")
    deadline = time.time() + args.timeout_s
    seen, saw_progress, progress_shape_checked, last = [], False, False, None
    phase_seen: dict[str, set] = {}
    phase_info_printed: dict[str, bool] = {}
    bad_phase = False
    while time.time() < deadline:
        s, last = jhttp("GET", base + f"/api/matches/{mid}", session=session)
        if s != 200:
            check(False, "poll GET /api/matches/{id}", f"status={s} {last}")
            return 1
        if not seen or seen[-1] != last["status"]:
            seen.append(last["status"])
            print(f"  status -> {last['status']}")
        prog = last.get("progress") or {}
        if last["status"] == "running" and not progress_shape_checked and "progress" in last:
            # A side that has not written progress.json yet must read as null (NoSuchKey), never an error / 403.
            progress_shape_checked = True
            check(set(prog) == {"red", "blue"} and all(v is None or isinstance(v, dict) for v in prog.values()),
                  "(c) running match: missing progress.json -> null per side", json.dumps(prog)[:200])
        if any(prog.get(side) for side in ("red", "blue")):
            saw_progress = True
        if last["status"] == "running":
            # phase contract (harness/tests/fixtures/progress_phases.json): INFO while progress.json is not there yet;
            # only a progress object carrying an unknown phase is a failure.
            for side in ("red", "blue"):
                p = prog.get(side)
                if not isinstance(p, dict):
                    if not phase_info_printed.get(side):
                        phase_info_printed[side] = True
                        print(f"INFO  {side}: no progress yet while running (container still starting)")
                    continue
                phase_seen.setdefault(side, set()).add(p.get("phase"))
                if KNOWN_PHASES is not None and p.get("phase") not in KNOWN_PHASES:
                    bad_phase = True
                    check(False, f"(c) {side} progress phase is a known phase",
                          f"phase={p.get('phase')!r} known={sorted(KNOWN_PHASES)}")
        if last["status"] in ("complete", "failed"):
            break
        time.sleep(5)
    check(last is not None and last["status"] == "complete", "match reached status=complete",
          f"statuses={seen} error={last.get('error') if last else None}")
    # Informational only: a fast match may finish between polls, so this must never fail the smoke test.
    print(f"INFO  live progress.json surfaced while running: {saw_progress}")
    for side, phases in sorted(phase_seen.items()):
        print(f"INFO  {side} progress phases seen while running: {sorted(str(p) for p in phases)}")
    if phase_seen and KNOWN_PHASES is not None and not bad_phase:
        check(True, "(c) every progress phase seen while running is a known phase",
              json.dumps({k: sorted(str(p) for p in v) for k, v in phase_seen.items()}))
    if not last or last["status"] != "complete":
        print(json.dumps({k: last.get(k) for k in ("status", "error", "results")}, default=str)[:3000] if last else "")
        return 1

    # 6. assertions on the finished match
    v = last.get("verdict") or {}
    check(v.get("winner") in ("red", "blue", "draw"), "verdict.winner present", str(v.get("winner")))
    check(bool(v.get("rationale")), "verdict.rationale present")
    check(set((v.get("kpi_score") or {})) == {"red", "blue"}, "verdict.kpi_score for both sides", json.dumps(v.get("kpi_score")))
    check(set((v.get("rubric_score") or {})) == {"red", "blue"}, "verdict.rubric_score for both sides", json.dumps(v.get("rubric_score")))
    check(set((v.get("blinding") or {}).values()) == {"red", "blue"}, "verdict.blinding mapping", json.dumps(v.get("blinding")))
    results = last.get("results") or {}
    for side in ("red", "blue"):
        r = results.get(side) or {}
        k = r.get("kpis") or {}
        check(r.get("status") in ("finished", "turn_limit", "token_limit", "timeout") and k.get("turns", 0) > 0
              and (k.get("input_tokens", 0) + k.get("output_tokens", 0)) > 0,
              f"{side} result + KPIs recorded", f"status={r.get('status')} error={r.get('error')} kpis={json.dumps(k)[:300]}")
        s, tr = jhttp("GET", base + f"/api/matches/{mid}/transcript/{side}", session=session)
        types = sorted({e.get("type") for e in tr}) if s == 200 and isinstance(tr, list) else []
        check(s == 200 and len(tr) > 0 and "model" in types, f"{side} transcript present", f"{len(tr) if isinstance(tr, list) else tr} events, types={types}")
    delta = last.get("elo_delta") or {}
    check(set(delta) == {"red", "blue"} and abs(delta["red"] + delta["blue"]) < 0.01, "match.elo_delta recorded and zero-sum", json.dumps(delta))
    s, board1 = jhttp("GET", base + "/api/leaderboard", session=session)
    elo1 = {r["model_key"]: r.get("elo") for r in board1} if s == 200 and isinstance(board1, list) else {}
    keys2 = (args.red, args.blue)
    have_elo = all(k in elo0 and k in elo1 and elo0[k] is not None and elo1[k] is not None for k in keys2)
    if have_elo:
        moved = {k: round(elo1[k] - elo0[k], 2) for k in keys2}
        check(abs(moved[args.red] - delta.get("red", 0)) < 0.05 and abs(moved[args.blue] - delta.get("blue", 0)) < 0.05,
              "leaderboard Elo moved by elo_delta",
              f"before={ {k: elo0[k] for k in moved} } after={ {k: elo1[k] for k in moved} }")
    else:
        check(False, "leaderboard Elo moved by elo_delta",
              f"missing/None Elo for {[k for k in keys2 if elo0.get(k) is None or elo1.get(k) is None]}")
    s, hist = jhttp("GET", base + "/api/matches", session=session)
    check(s == 200 and any(x["match_id"] == mid for x in hist), "match appears in GET /api/matches history")

    # 7. (d) redeem throttling (route throttle: rate 2/s, burst 5)
    if not args.no_throttle_check:
        codes = [jhttp("POST", base + "/api/auth/redeem", {"token": "x" * 43})[0] for _ in range(40)]
        check(429 in codes, "(d) /api/auth/redeem is throttled (429 seen in a 40-request burst)", f"codes={sorted(set(codes))}")

    print("\n=== SMOKE RESULT ===")
    print(f"match_id={mid} winner={v.get('winner')} judge={v.get('judge_model_key')}/{v.get('mode')}")
    print(f"kpi_score={json.dumps(v.get('kpi_score'))} rubric_score={json.dumps(v.get('rubric_score'))} total={json.dumps(v.get('total'))}")
    print(f"elo_delta={json.dumps(delta)}")
    for side in ("red", "blue"):
        r = results[side]
        print(f"{side}: {r.get('model_key')} status={r.get('status')} kpis={json.dumps(r.get('kpis'))}")
    print("FAILED: " + ", ".join(failures) if failures else "ALL CHECKS PASSED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
