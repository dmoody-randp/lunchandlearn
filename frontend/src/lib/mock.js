// In-memory fake of the SPEC §8 API, used when VITE_MOCK=1 so the whole UI can be
// demoed with no backend. It is a `fetch` replacement, so the real API client
// (auth header, 401 handling, error shapes) is exercised end to end.
import {loadSession} from './session.js'

const CATALOG = [
  ['ergo', 'Amazon Ergo-1.0', 'us.amazon.ergo-1.0', 1.0, 3.0],
  ['opus-5-5', 'Claude Opus 5.5', 'us.anthropic.claude-opus-5-5', 15.0, 75.0],
  ['sonnet-5-5', 'Claude Sonnet 5.5', 'us.anthropic.claude-sonnet-5-5', 3.0, 15.0],
  ['haiku-5-5', 'Claude Haiku 5.5', 'us.anthropic.claude-haiku-5-5', 1.0, 5.0],
  ['nova-pro', 'Amazon Nova Pro', 'us.amazon.nova-pro-v1:0', 0.8, 3.2],
  ['nova-2-lite', 'Amazon Nova 2 Lite', 'us.amazon.nova-2-lite-v1:0', 0.3, 2.5],
]

const SEED_TASKS = [
  ['Fix the failing pagination test', 'coding', 'medium', ['files', 'shell', 'python'], 'pytest -q'],
  ['Write a CSV de-duplication CLI', 'coding', 'easy', ['files', 'shell', 'python'], 'pytest tests/'],
  ['Refactor a 400-line function', 'coding', 'hard', ['files', 'shell'], 'pytest -q && ruff check'],
  ['Summarize a 40-page incident report', 'agentic', 'easy', ['files'], null],
  ['Plan a zero-downtime DB migration', 'agentic', 'hard', ['files', 'python'], null],
]

const ACTIONS = [
  ['read_file', {path: 'src/pager.py'}],
  ['run_shell', {cmd: 'pytest -q'}],
  ['run_python', {code: 'import src.pager as p; print(p.paginate(range(10), 3, 2))'}],
  ['write_file', {path: 'src/pager.py'}],
  ['list_dir', {path: '.'}],
  ['run_shell', {cmd: 'ruff check'}],
]

// A task whose name contains this marker makes every match on it end `failed` (workflow error;
// the blue corner ends with status `error`), so the failure UI can be exercised without a backend.
export const MOCK_FAIL_MARKER = '[mock-fail]'

const STEP_MS = 1100 // one simulated turn per side per ~1.1s
const QUEUE_MS = 1500
// After "running" begins the fake container cold-starts: no progress.json at all for COLD_MS, then the harness
// reports phase 'starting' until STARTUP_MS has passed, then phase 'running' with live turns, then phase 'done'
// (frozen heartbeat) for a side whose turns are exhausted while the other side is still going.
const COLD_MS = 1200
const STARTUP_MS = 3000
const JUDGE_MS = 3500

function hash(s) {
  let h = 2166136261
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619)
  return h >>> 0
}
const hex = n => Array.from({length: n}, () => Math.floor(Math.random() * 16).toString(16)).join('')
const iso = ms => new Date(ms).toISOString()
const r1 = n => Math.round(n * 10) / 10

export function createMockFetch({now = () => Date.now()} = {}) {
  const ratings = Object.fromEntries(
    CATALOG.map(([k], i) => [k, {model_key: k, elo: 1500 + [40, 80, 20, -30, -45, -65][i], wins: 0, losses: 0, draws: 0, matches: 0}]),
  )
  const tasks = SEED_TASKS.map(([name, type, difficulty, tools, check], i) => ({
    task_id: 't-' + (0x1a2b3c4d + i * 0x111).toString(16).padStart(8, '0'),
    name,
    type,
    difficulty,
    prompt: `${name}. Work inside /workspace and finish with a short summary of what you did.`,
    tools,
    check_command: check,
    rubric: 'Prefer correct, minimal, well-verified changes.',
    limits: {max_turns: 20, timeout_s: 900, max_tokens: 200000},
    created_at: iso(now() - 86400000),
    created_by: 'seed',
  }))
  const matches = new Map()

  function plan(m) {
    // Deterministic per-match turn counts so repeated polls agree.
    const h = hash(m.match_id)
    const redTurns = 8 + (h % 9)
    const blueTurns = 8 + ((h >>> 8) % 9)
    return {redTurns, blueTurns, h}
  }

  function newMatch({task, red, blue, judge_model_key, judge_mode, created}) {
    const m = {
      match_id: 'm-' + hex(12),
      gsi_pk: 'MATCH',
      created_at: iso(created),
      task_id: task.task_id,
      task_name: task.name,
      red: {model_key: red},
      blue: {model_key: blue},
      judge: {model_key: judge_model_key || 'opus-5-5', mode: judge_mode || 'single'},
      status: 'queued',
      execution_arn: 'arn:aws:states:us-east-1:000000000000:execution:llm-arena-match:mock',
      error: null,
    }
    matches.set(m.match_id, m)
    return m
  }

  function sideKpis(m, side, turns) {
    const h = hash(m.match_id + side)
    const tool_calls = Math.round(turns * 1.4)
    const input_tokens = turns * (4000 + (h % 1500))
    const output_tokens = turns * (350 + (h % 200))
    const cat = CATALOG.find(c => c[0] === m[side].model_key)
    return {
      turns,
      tool_calls,
      tool_errors: h % 3,
      input_tokens,
      output_tokens,
      cost_usd: Math.round(((input_tokens * cat[3] + output_tokens * cat[4]) / 1e6) * 1000) / 1000,
      wall_clock_s: r1(turns * (STEP_MS / 1000) * 9),
      check_passed: ((h >>> 4) % 5) !== 0,
      check_output: '4 passed in 0.31s',
      files_changed: 1 + (h % 3),
    }
  }

  function fail(m, plans) {
    const results = {}
    for (const [side, turns] of [['red', plans.redTurns], ['blue', Math.max(1, Math.floor(plans.blueTurns / 2))]]) {
      const broke = side === 'blue'
      results[side] = {
        match_id: m.match_id,
        side,
        model_key: m[side].model_key,
        bedrock_id: CATALOG.find(c => c[0] === m[side].model_key)[2],
        status: broke ? 'error' : 'finished',
        final_answer: broke ? null : 'Fixed the off-by-one in paginate() and added a regression test.',
        error: broke ? 'harness container exited with code 137' : null,
        kpis: sideKpis(m, side, turns),
      }
    }
    m.results = results
    m.error = 'Contestant blue crashed: harness container exited with code 137'
    m.completed_at = iso(now())
    m.status = 'failed'
  }

  function finish(m, plans) {
    const results = {}
    for (const [side, turns] of [['red', plans.redTurns], ['blue', plans.blueTurns]]) {
      results[side] = {
        match_id: m.match_id,
        side,
        model_key: m[side].model_key,
        bedrock_id: CATALOG.find(c => c[0] === m[side].model_key)[2],
        status: 'finished',
        final_answer: 'Fixed the off-by-one in paginate() and added a regression test.',
        error: null,
        kpis: sideKpis(m, side, turns),
      }
    }
    const kpi = {}
    const rubric = {}
    for (const side of ['red', 'blue']) {
      const k = results[side].kpis
      kpi[side] = r1(Math.min(100, 20 + (k.check_passed ? 40 : 0) + Math.max(0, 40 - k.turns * 1.4)))
      rubric[side] = 60 + ((hash(m.match_id + side + 'r') % 31))
    }
    const total = {red: r1(0.5 * kpi.red + 0.5 * rubric.red), blue: r1(0.5 * kpi.blue + 0.5 * rubric.blue)}
    const diff = total.red - total.blue
    const winner = Math.abs(diff) < 1 ? 'draw' : diff > 0 ? 'red' : 'blue'
    const redIsX = plans.h % 2 === 0
    const blinding = redIsX ? {X: 'red', Y: 'blue'} : {X: 'blue', Y: 'red'}
    const winLabel = winner === 'draw' ? 'draw' : Object.keys(blinding).find(k => blinding[k] === winner)
    m.results = results
    m.verdict = {
      winner,
      judge_model_key: m.judge.model_key,
      mode: m.judge.mode,
      blinding,
      kpi_score: kpi,
      rubric_score: rubric,
      total,
      rationale:
        winner === 'draw'
          ? 'Contestants X and Y were effectively level: both fixed the bug with comparable verification. Declared a draw.'
          : `Contestant ${winLabel} diagnosed the root cause earlier and verified the fix, while the other burned extra turns on unrelated edits. De-blinded: ${winLabel} was the ${winner} corner (${m[winner].model_key}).`,
      // both_orders: the judge scores the pair twice, once per presentation order.
      raw_judgements:
        m.judge.mode === 'both_orders'
          ? [
              {order: 'XY', X: {score: 80}, Y: {score: 70}, winner: 'X'},
              {order: 'YX', X: {score: 78}, Y: {score: 72}, winner: 'X'},
            ]
          : [{X: {score: 80}, Y: {score: 70}, winner: 'X'}],
    }
    // Elo (K=32), applied once.
    const sr = winner === 'red' ? 1 : winner === 'draw' ? 0.5 : 0
    const ra = ratings[m.red.model_key]
    const rb = ratings[m.blue.model_key]
    const ea = 1 / (1 + 10 ** ((rb.elo - ra.elo) / 400))
    const d = 32 * (sr - ea)
    ra.elo += d
    rb.elo -= d
    ra.matches++
    rb.matches++
    if (winner === 'draw') {
      ra.draws++
      rb.draws++
    } else {
      const [w, l] = winner === 'red' ? [ra, rb] : [rb, ra]
      w.wins++
      l.losses++
    }
    m.elo_delta = {red: r1(d), blue: r1(-d)}
    m.completed_at = iso(now())
    m.status = 'complete'
  }

  // Derive status/progress from wall-clock time since creation.
  function refresh(m) {
    if (m.status === 'complete' || m.status === 'failed') return
    const p = plan(m)
    const el = now() - Date.parse(m.created_at)
    const runMs = STARTUP_MS + Math.max(p.redTurns, p.blueTurns) * STEP_MS
    if (el < QUEUE_MS) m.status = 'queued'
    else if (el < QUEUE_MS + runMs) m.status = 'running'
    else if (el < QUEUE_MS + runMs + JUDGE_MS) m.status = 'judging'
    else if (String(m.task_name).includes(MOCK_FAIL_MARKER)) fail(m, p)
    else finish(m, p)
  }

  function turnsNow(m, side) {
    const p = plan(m)
    const el = now() - Date.parse(m.created_at) - QUEUE_MS - STARTUP_MS
    const total = side === 'red' ? p.redTurns : p.blueTurns
    return Math.max(0, Math.min(total, Math.floor(el / STEP_MS)))
  }

  // The real harness flushes progress.json every ~3 s, so the heartbeat age cycles 0..3 s.
  const heartbeat = () => iso(Math.floor(now() / 3000) * 3000)

  function progress(m, side) {
    const sinceRunning = now() - Date.parse(m.created_at) - QUEUE_MS
    if (sinceRunning < COLD_MS) return null // container still starting: the harness has not written progress.json
    const started_at = iso(Date.parse(m.created_at) + QUEUE_MS + COLD_MS)
    if (sinceRunning < STARTUP_MS) {
      return {
        phase: 'starting',
        started_at,
        turns: 0,
        tool_calls: 0,
        tokens: 0,
        last_action: sinceRunning < (COLD_MS + STARTUP_MS) / 2 ? 'Downloading workspace' : 'Preparing model',
        updated_at: heartbeat(),
      }
    }
    const turns = turnsNow(m, side)
    const k = sideKpis(m, side, turns)
    const total = side === 'red' ? plan(m).redTurns : plan(m).blueTurns
    if (turns >= total) {
      // This side's planned turns are exhausted while the other corner is still going: like the real harness it
      // writes a final phase 'done' snapshot and then stops updating, so updated_at freezes at the finish time.
      return {
        phase: 'done',
        started_at,
        turns,
        tool_calls: k.tool_calls,
        tokens: k.input_tokens + k.output_tokens,
        last_action: 'finished',
        updated_at: iso(Date.parse(m.created_at) + QUEUE_MS + STARTUP_MS + total * STEP_MS),
      }
    }
    const [name, args] = ACTIONS[(hash(m.match_id + side) + turns) % ACTIONS.length]
    return {
      phase: 'running',
      started_at,
      turns,
      tool_calls: k.tool_calls,
      tokens: k.input_tokens + k.output_tokens,
      last_action: turns ? `${name} ${JSON.stringify(args)}` : 'Waiting for model…',
      updated_at: heartbeat(),
    }
  }

  function transcript(m, side) {
    const turns = m.status === 'complete' ? m.results[side].kpis.turns : turnsNow(m, side)
    const start = Date.parse(m.created_at) + QUEUE_MS + STARTUP_MS
    const events = []
    for (let i = 1; i <= turns; i++) {
      const [name, args] = ACTIONS[(hash(m.match_id + side) + i) % ACTIONS.length]
      const t = start + i * STEP_MS
      events.push({t: iso(t), type: 'model', turn: i, text: `Let me look at the code and run the tests.`, tool_uses: [name]})
      events.push({t: iso(t + 10), type: 'tool_call', tool: name, id: `tu-${i}`, input: args})
      events.push({t: iso(t + 20), type: 'tool_result', tool: name, id: `tu-${i}`, status: i % 5 === 0 ? 'error' : 'success', output: i % 5 === 0 ? 'FAILED tests/test_pager.py::test_last_page' : 'ok'})
    }
    if (m.status === 'complete') {
      const k = m.results[side].kpis
      events.push({t: m.completed_at, type: 'check', command: 'pytest -q', passed: k.check_passed, output: k.check_output})
    }
    return events.slice(-500)
  }

  const ratingView = r => ({
    ...r,
    elo: r1(r.elo),
    win_pct: r.matches ? r1((r.wins / r.matches) * 100) : 0,
    updated_at: iso(now()),
  })

  // GET /matches omits the heavy fields (verdict.raw_judgements, results.*.final_answer/check_output).
  function listView(m) {
    refresh(m)
    const out = {...m}
    if (m.verdict) {
      const {raw_judgements, ...verdict} = m.verdict
      out.verdict = verdict
    }
    if (m.results) {
      out.results = {}
      for (const [side, r] of Object.entries(m.results)) {
        const {final_answer, ...rest} = r
        const {check_output, ...kpis} = r.kpis
        out.results[side] = {...rest, kpis}
      }
    }
    return out
  }

  function detail(m) {
    refresh(m)
    const out = {...m}
    if (m.status === 'running') out.progress = {red: progress(m, 'red'), blue: progress(m, 'blue')}
    return out
  }

  // Seed a few finished matches so History / Leaderboard are not empty.
  // The last one is judged in both_orders mode.
  const seedKeys = [
    ['ergo', 'opus-5-5'],
    ['sonnet-5-5', 'nova-pro'],
    ['haiku-5-5', 'nova-2-lite'],
    ['opus-5-5', 'sonnet-5-5', 'both_orders'],
  ]
  seedKeys.forEach(([red, blue, judge_mode], i) => {
    const created = now() - (i + 1) * 3600000
    const m = newMatch({task: tasks[i % tasks.length], red, blue, judge_mode, created})
    finish(m, plan(m))
    m.completed_at = iso(created + 600000)
  })

  function json(status, body) {
    return new Response(JSON.stringify(body), {status, headers: {'Content-Type': 'application/json'}})
  }

  return async function mockFetch(url, init = {}) {
    await new Promise(r => setTimeout(r, 60)) // feel like a network
    const path = String(url).replace(/^.*\/api/, '').split('?')[0]
    const method = (init.method || 'GET').toUpperCase()
    const body = init.body ? JSON.parse(init.body) : {}
    let m

    if (method === 'GET' && path === '/health') return json(200, {ok: true})
    if (method === 'POST' && path === '/auth/redeem') {
      if (!body.token || body.token === 'expired') return json(401, {error: 'invalid or expired token'})
      return json(200, {session: 'mock.' + hex(24), expires_at: iso(now() + 7 * 86400000)})
    }

    const s = loadSession()
    if (!s || !String(s.session).startsWith('mock.')) return json(401, {error: 'unauthorized'})

    if (method === 'GET' && path === '/models') {
      return json(200, CATALOG.map(([k, display, bedrock_id, pin, pout]) => ({
        model_key: k, display, bedrock_id, price_in: pin, price_out: pout, ...ratingView(ratings[k]),
      })))
    }
    if (method === 'GET' && path === '/tasks') return json(200, tasks)
    if (method === 'GET' && (m = /^\/tasks\/([^/]+)$/.exec(path))) {
      const t = tasks.find(x => x.task_id === m[1])
      return t ? json(200, t) : json(404, {error: 'task not found'})
    }
    if (method === 'POST' && path === '/tasks') {
      for (const f of ['name', 'type', 'difficulty', 'prompt']) if (!body[f]) return json(400, {error: `${f} is required`})
      if (!Array.isArray(body.tools) || !body.tools.length) return json(400, {error: 'tools is required'})
      const {workspace_files, ...rest} = body
      const t = {
        check_command: null, rubric: null, ...rest,
        task_id: 't-' + hex(8),
        limits: {max_turns: 40, timeout_s: 900, max_tokens: 200000, ...(body.limits || {})},
        created_at: iso(now()), created_by: 'user',
      }
      if (workspace_files) t.workspace_s3_key = `tasks/${t.task_id}/workspace.zip`
      tasks.push(t)
      return json(200, t)
    }
    if (method === 'POST' && path === '/matches') {
      const task = tasks.find(x => x.task_id === body.task_id)
      if (!task) return json(400, {error: 'unknown task_id'})
      if (!ratings[body.red] || !ratings[body.blue]) return json(400, {error: 'unknown model key'})
      if (body.red === body.blue) return json(400, {error: 'red and blue must differ'})
      return json(200, newMatch({task, red: body.red, blue: body.blue, judge_model_key: body.judge_model_key, judge_mode: body.judge_mode, created: now()}))
    }
    if (method === 'GET' && path === '/matches') {
      return json(200, [...matches.values()].map(listView).sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, 50))
    }
    if (method === 'GET' && (m = /^\/matches\/([^/]+)\/transcript\/(red|blue)$/.exec(path))) {
      const mm = matches.get(m[1])
      if (!mm) return json(404, {error: 'match not found'})
      refresh(mm)
      return json(200, transcript(mm, m[2]))
    }
    if (method === 'GET' && (m = /^\/matches\/([^/]+)$/.exec(path))) {
      const mm = matches.get(m[1])
      return mm ? json(200, detail(mm)) : json(404, {error: 'match not found'})
    }
    if (method === 'GET' && path === '/leaderboard') {
      return json(200, Object.values(ratings)
        .sort((a, b) => b.elo - a.elo)
        .map(r => ({display: CATALOG.find(c => c[0] === r.model_key)[1], ...ratingView(r)})))
    }
    return json(404, {error: 'not found'})
  }
}
