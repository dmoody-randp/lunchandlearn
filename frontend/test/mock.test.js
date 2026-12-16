import {beforeEach, describe, expect, it} from 'vitest'
import {createClient} from '../src/lib/api.js'
import {createMockFetch, MOCK_FAIL_MARKER} from '../src/lib/mock.js'
import {loadSession, saveSession} from '../src/lib/session.js'

describe('VITE_MOCK in-memory API', () => {
  let clock
  let api
  beforeEach(() => {
    localStorage.clear()
    clock = Date.now()
    api = createClient({fetchImpl: createMockFetch({now: () => clock})})
  })

  it('requires a session (401 → cleared) and accepts a redeemed one', async () => {
    saveSession({session: 'garbage', expires_at: null})
    await expect(api.tasks()).rejects.toMatchObject({status: 401})
    expect(loadSession()).toBeNull()
    const s = await api.redeem('anything')
    saveSession(s)
    expect((await api.tasks()).length).toBeGreaterThan(0)
  })

  it('runs a full match: queued → running (progress) → judging → complete with verdict', async () => {
    saveSession(await api.redeem('demo'))
    const [task] = await api.tasks()
    const m = await api.createMatch({task_id: task.task_id, red: 'ergo', blue: 'opus-5-5', judge_model_key: 'opus-5-5', judge_mode: 'single'})
    expect(m.status).toBe('queued')

    clock += 6000
    const running = await api.match(m.match_id)
    expect(running.status).toBe('running')
    expect(running.progress.red.turns).toBeGreaterThan(0)
    expect((await api.transcript(m.match_id, 'red')).length).toBeGreaterThan(0)

    const seen = new Set()
    for (let i = 0; i < 40 && !['complete', 'failed'].includes((await api.match(m.match_id)).status); i++) {
      clock += 2000
      seen.add((await api.match(m.match_id)).status)
    }
    const done = await api.match(m.match_id)
    expect(seen.has('judging')).toBe(true)
    expect(done.status).toBe('complete')
    expect(['X', 'Y'].every(k => ['red', 'blue'].includes(done.verdict.blinding[k]))).toBe(true)
    expect(done.verdict.total).toHaveProperty('red')
    expect(done.elo_delta.red + done.elo_delta.blue).toBeCloseTo(0, 5)
    expect((await api.leaderboard())[0]).toHaveProperty('elo')
  })

  it('emits the progress phases in order: no progress.json → starting → running', async () => {
    saveSession(await api.redeem('demo'))
    const [task] = await api.tasks()
    const m = await api.createMatch({task_id: task.task_id, red: 'ergo', blue: 'opus-5-5', judge_model_key: 'opus-5-5', judge_mode: 'single'})
    clock += 1500 + 300 // queue over, container cold-starting: running but nothing written yet
    const cold = await api.match(m.match_id)
    expect(cold.status).toBe('running')
    expect(cold.progress).toEqual({red: null, blue: null})
    clock += 1500 // harness alive, still preparing
    const starting = await api.match(m.match_id)
    expect(starting.progress.red).toMatchObject({phase: 'starting', turns: 0, tokens: 0})
    expect(starting.progress.red.last_action).toBeTruthy()
    expect(starting.progress.red.started_at).toBeTruthy()
    clock += 2500
    const running = await api.match(m.match_id)
    expect(running.progress.blue).toMatchObject({phase: 'running'})
    expect(running.progress.blue.turns).toBeGreaterThan(0)
  })

  it('a both_orders match completes with a verdict carrying one judgement per ordering', async () => {
    saveSession(await api.redeem('demo'))
    const [task] = await api.tasks()
    const m = await api.createMatch({task_id: task.task_id, red: 'sonnet-5-5', blue: 'haiku-5-5', judge_model_key: 'opus-5-5', judge_mode: 'both_orders'})
    expect(m.judge.mode).toBe('both_orders')
    clock += 120000
    const done = await api.match(m.match_id)
    expect(done.status).toBe('complete')
    expect(done.verdict).toMatchObject({mode: 'both_orders', judge_model_key: 'opus-5-5'})
    expect(['red', 'blue', 'draw']).toContain(done.verdict.winner)
    expect(done.verdict.raw_judgements.map(j => j.order)).toEqual(['XY', 'YX'])
  })

  it('seeds a finished both_orders match in the history', async () => {
    saveSession(await api.redeem('demo'))
    const seeded = (await api.matches()).filter(x => x.verdict?.mode === 'both_orders')
    expect(seeded).toHaveLength(1)
    expect(seeded[0].status).toBe('complete')
  })

  it(`a task named with ${MOCK_FAIL_MARKER} produces a failed match: no verdict, no Elo change, a crashed side`, async () => {
    saveSession(await api.redeem('demo'))
    const before = await api.leaderboard()
    const task = await api.createTask({name: `Doomed ${MOCK_FAIL_MARKER}`, type: 'coding', difficulty: 'easy', prompt: 'p', tools: ['files']})
    const m = await api.createMatch({task_id: task.task_id, red: 'ergo', blue: 'opus-5-5', judge_model_key: 'opus-5-5', judge_mode: 'single'})
    clock += 6000
    expect((await api.match(m.match_id)).status).toBe('running')
    clock += 120000
    const failed = await api.match(m.match_id)
    expect(failed.status).toBe('failed')
    expect(failed.error).toBeTruthy()
    expect(failed).not.toHaveProperty('verdict')
    expect(failed).not.toHaveProperty('elo_delta')
    expect(failed.results.blue.status).toBe('error')
    expect((await api.leaderboard()).map(r => r.elo)).toEqual(before.map(r => r.elo))
    expect((await api.match(m.match_id)).status).toBe('failed') // stays failed on later polls
  })

  it('validates match and task creation', async () => {
    saveSession(await api.redeem('demo'))
    const [task] = await api.tasks()
    await expect(api.createMatch({task_id: task.task_id, red: 'ergo', blue: 'ergo'})).rejects.toMatchObject({status: 400})
    const t = await api.createTask({name: 'n', type: 'coding', difficulty: 'easy', prompt: 'p', tools: ['files'], workspace_files: {'a.py': 'x'}})
    expect(t.workspace_s3_key).toMatch(/workspace\.zip$/)
    expect((await api.tasks()).some(x => x.task_id === t.task_id)).toBe(true)
  })
})

describe('API shape conformance (B3 contract)', () => {
  it('lists are bare arrays; models/leaderboard carry rating fields; list view omits heavy fields', async () => {
    localStorage.clear()
    const fetchImpl = createMockFetch()
    const raw = async path => {
      const res = await fetchImpl('/api' + path, {headers: {Authorization: 'Bearer ' + loadSession().session}})
      return res.json()
    }
    const api = createClient({fetchImpl})
    saveSession(await api.redeem('demo'))

    for (const p of ['/models', '/tasks', '/matches', '/leaderboard']) expect(Array.isArray(await raw(p))).toBe(true)
    const fields = ['model_key', 'display', 'elo', 'wins', 'losses', 'draws', 'matches', 'win_pct', 'updated_at']
    for (const p of ['/models', '/leaderboard']) expect(Object.keys((await raw(p))[0])).toEqual(expect.arrayContaining(fields))
    expect(Object.keys((await raw('/models'))[0])).toEqual(expect.arrayContaining(['bedrock_id', 'price_in', 'price_out']))

    const [listed] = await raw('/matches')
    expect(listed.verdict).not.toHaveProperty('raw_judgements')
    expect(listed.results.red).not.toHaveProperty('final_answer')
    expect(listed.results.red.kpis).not.toHaveProperty('check_output')
    const detail = await raw(`/matches/${listed.match_id}`)
    expect(detail.verdict).toHaveProperty('raw_judgements')
    expect(detail.results.red).toHaveProperty('final_answer')
    expect(Array.isArray(await raw(`/matches/${listed.match_id}/transcript/red`))).toBe(true)
  })

  it('POST /matches returns 400 {error} for unknown task, unknown model and red==blue', async () => {
    localStorage.clear()
    const api = createClient({fetchImpl: createMockFetch()})
    saveSession(await api.redeem('demo'))
    const [task] = await api.tasks()
    for (const body of [
      {task_id: 't-nope', red: 'ergo', blue: 'opus-5-5'},
      {task_id: task.task_id, red: 'nope', blue: 'opus-5-5'},
      {task_id: task.task_id, red: 'ergo', blue: 'ergo'},
    ]) {
      await expect(api.createMatch(body)).rejects.toMatchObject({status: 400, message: expect.any(String)})
    }
  })
})
