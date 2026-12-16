import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest'
import React, {act} from 'react'
import {createRoot} from 'react-dom/client'
import './helpers.js'
import {fighterPhase, fmtElapsed, heartbeatAgeS, heartbeatText, isStale, STALE_S} from '../src/lib/phase.js'

const api = vi.hoisted(() => ({match: vi.fn(), transcript: vi.fn(), models: vi.fn(), task: vi.fn()}))
vi.mock('../src/lib/client.js', () => ({api, MOCK: false}))

const {default: Match} = await import('../src/screens/Match.jsx')

const T0 = Date.parse('2026-05-01T12:00:00Z')
const iso = ms => new Date(ms).toISOString()
const advance = ms =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })

const mk = (status, extra = {}) => ({
  match_id: 'm1',
  task_id: 't-1',
  task_name: 'Task',
  red: {model_key: 'ergo'},
  blue: {model_key: 'opus-5-5'},
  judge: {model_key: 'opus-5-5', mode: 'single'},
  created_at: iso(T0),
  error: null,
  status,
  ...extra,
})
const prog = (over = {}) => ({
  phase: 'running',
  started_at: iso(T0),
  turns: 3,
  tool_calls: 4,
  tokens: 12345,
  last_action: 'run_shell: pytest -q',
  updated_at: iso(T0),
  ...over,
})

describe('phase helpers (pure)', () => {
  it('derives a phase from status + progress', () => {
    expect(fighterPhase(mk('queued'), 'red').phase).toBe('queued')
    expect(fighterPhase(mk('running'), 'red').phase).toBe('starting')
    expect(fighterPhase(mk('running', {progress: {red: null, blue: null}}), 'red').phase).toBe('starting')
    expect(fighterPhase(mk('running', {progress: {red: prog({phase: 'starting'})}}), 'red').phase).toBe('starting')
    expect(fighterPhase(mk('running', {progress: {red: prog()}}), 'red').phase).toBe('running')
    // progress.json written by an older harness (no phase field) still counts as running
    expect(fighterPhase(mk('running', {progress: {red: prog({phase: undefined})}}), 'red').phase).toBe('running')
    expect(fighterPhase(mk('running', {progress: {red: prog({phase: 'done'})}}), 'red').phase).toBe('finishing')
    expect(fighterPhase(mk('judging'), 'red').phase).toBe('judging')
    expect(fighterPhase(mk('complete'), 'red').phase).toBe('complete')
    expect(fighterPhase(mk('failed'), 'red').phase).toBe('failed')
  })

  it('formats heartbeat age and staleness at the 30 s threshold', () => {
    const now = T0 + 7000
    expect(heartbeatAgeS({updated_at: iso(T0)}, now)).toBe(7)
    expect(heartbeatAgeS({updated_at: iso(now + 5000)}, now)).toBe(0) // clock skew never goes negative
    expect(heartbeatAgeS({updated_at: 'garbage'}, now)).toBeNull()
    expect(heartbeatAgeS(null, now)).toBeNull()
    expect(heartbeatText(7)).toBe('last update 7s ago')
    expect(heartbeatText(STALE_S)).toBe('last update 30s ago')
    expect(isStale(STALE_S)).toBe(false)
    expect(isStale(STALE_S + 1)).toBe(true)
    expect(heartbeatText(75)).toBe('last update 1m 15s ago — still working…')
    expect(heartbeatText(null)).toBe('')
  })

  it('formats elapsed as m:ss / h:mm:ss', () => {
    expect(fmtElapsed(iso(T0), T0)).toBe('0:00')
    expect(fmtElapsed(iso(T0), T0 + 65000)).toBe('1:05')
    expect(fmtElapsed(iso(T0), T0 + 3725000)).toBe('1:02:05')
    expect(fmtElapsed(undefined, T0)).toBe('')
  })
})

describe('Match screen phase indicators (fake timers)', () => {
  let root
  let el
  const render = () => act(async () => root.render(React.createElement(Match, {id: 'm1'})))
  const q = sel => el.querySelector(sel)
  const text = sel => q(sel)?.textContent

  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(T0)
    api.match.mockReset()
    api.transcript.mockReset().mockResolvedValue([])
    api.models.mockReset().mockResolvedValue([])
    api.task.mockReset().mockResolvedValue(null)
    el = document.createElement('div')
    document.body.appendChild(el)
    root = createRoot(el)
  })
  afterEach(() => {
    act(() => root.unmount())
    el.remove()
    vi.useRealTimers()
  })

  it('queued: "Waiting for a ring…" for both fighters, bar animating', async () => {
    api.match.mockResolvedValue(mk('queued'))
    await render()
    for (const side of ['red', 'blue']) {
      expect(q(`[data-testid=phase-${side}]`).dataset.phase).toBe('queued')
      expect(text(`[data-testid=phase-${side}]`)).toContain('Waiting for a ring…')
    }
    expect(q('[data-testid=indeterminate-bar]')).not.toBeNull()
  })

  it('running with no progress.json yet: "Starting container… (usually up to a minute)", no heartbeat', async () => {
    api.match.mockResolvedValue(mk('running', {progress: {red: null, blue: null}}))
    await render()
    expect(q('[data-testid=phase-red]').dataset.phase).toBe('starting')
    expect(text('[data-testid=phase-red]')).toContain('Starting container… (usually up to a minute)')
    expect(text('[data-testid=phase-blue]')).toContain('Starting container…')
    expect(q('[data-testid=heartbeat-red]')).toBeNull()
    expect(q('[data-testid=pulse-red]').className).toContain('pulse')
  })

  it('running with a harness "starting" progress.json: still starting, shows its last action and heartbeat', async () => {
    const starting = prog({phase: 'starting', turns: 0, tool_calls: 0, tokens: 0, last_action: 'Downloading workspace'})
    api.match.mockResolvedValue(mk('running', {progress: {red: starting, blue: null}}))
    await render()
    expect(q('[data-testid=phase-red]').dataset.phase).toBe('starting')
    expect(text('[data-testid=last-action-red]')).toBe('Downloading workspace')
    expect(text('[data-testid=heartbeat-red]')).toBe('last update 0s ago')
    expect(q('[data-testid=phase-blue]').dataset.phase).toBe('starting')
    expect(q('[data-testid=heartbeat-blue]')).toBeNull()
  })

  it('running with progress: "Agent running", pulse, live turns/tokens/tool calls and last action', async () => {
    api.match.mockResolvedValue(mk('running', {progress: {red: prog(), blue: prog({turns: 1, tool_calls: 0, tokens: 900})}}))
    await render()
    const red = q('[data-testid=phase-red]')
    expect(red.dataset.phase).toBe('running')
    expect(red.textContent).toContain('Agent running')
    expect(q('[data-testid=pulse-red]').className).toContain('pulse')
    expect(text('[data-testid=last-action-red]')).toBe('run_shell: pytest -q')
    const stats = el.querySelector('.fighter.red .stats').textContent
    expect(stats).toContain('3Turns')
    expect(stats).toContain('4Tool calls')
    expect(stats).toContain('12.3kTokens')
    expect(el.querySelector('.fighter.blue .stats').textContent).toContain('900Tokens')
  })

  it('heartbeat ticks every second between polls', async () => {
    api.match.mockResolvedValue(mk('running', {progress: {red: prog(), blue: prog()}}))
    await render()
    expect(text('[data-testid=heartbeat-red]')).toBe('last update 0s ago')
    await advance(1000)
    expect(text('[data-testid=heartbeat-red]')).toBe('last update 1s ago')
    await advance(1000)
    expect(text('[data-testid=heartbeat-red]')).toBe('last update 2s ago')
    await advance(3000)
    expect(text('[data-testid=heartbeat-red]')).toBe('last update 5s ago')
    expect(q('[data-testid=heartbeat-red]').dataset.stale).toBe('false')
  })

  it('a fresh poll resets the heartbeat', async () => {
    let updated = T0
    api.match.mockImplementation(async () => mk('running', {progress: {red: prog({updated_at: iso(updated)}), blue: prog()}}))
    await render()
    await advance(10000)
    expect(text('[data-testid=heartbeat-red]')).toBe('last update 10s ago')
    updated = T0 + 10000 // harness flushed at +10 s; next poll sees it
    await advance(2000)
    expect(text('[data-testid=heartbeat-red]')).toBe('last update 2s ago')
  })

  it('goes amber "still working…" after 30 s without an update and never shows an error', async () => {
    api.match.mockResolvedValue(mk('running', {progress: {red: prog(), blue: prog()}}))
    await render()
    await advance(30000)
    let hb = q('[data-testid=heartbeat-red]')
    expect(hb.dataset.stale).toBe('false')
    expect(hb.textContent).toBe('last update 30s ago')
    await advance(1000)
    hb = q('[data-testid=heartbeat-red]')
    expect(hb.dataset.stale).toBe('true')
    expect(hb.className).toContain('stale')
    expect(hb.textContent).toBe('last update 31s ago — still working…')
    await advance(120000)
    expect(text('[data-testid=heartbeat-red]')).toContain('still working…')
    expect(q('.note.err')).toBeNull()
    expect(el.textContent).not.toMatch(/error|failed|stuck|timed out/i)
    expect(q('[data-testid=phase-red]').dataset.phase).toBe('running')
  })

  it('judging: "Judge deliberating…"', async () => {
    api.match.mockResolvedValue(mk('judging'))
    await render()
    expect(q('[data-testid=phase-red]').dataset.phase).toBe('judging')
    expect(text('[data-testid=phase-red]')).toContain('Judge deliberating…')
    expect(text('[data-testid=phase-blue]')).toContain('Judge deliberating…')
    expect(q('[data-testid=indeterminate-bar]')).not.toBeNull()
  })

  it('whole-match elapsed timer counts up from created_at every second', async () => {
    vi.setSystemTime(T0 + 65000)
    api.match.mockResolvedValue(mk('running', {progress: {red: null, blue: null}}))
    await render()
    expect(text('[data-testid=elapsed]')).toContain('1:05')
    await advance(1000)
    expect(text('[data-testid=elapsed]')).toContain('1:06')
    await advance(4000)
    expect(text('[data-testid=elapsed]')).toContain('1:10')
  })

  it('terminal: no phase indicators or animated bar, and the timer stops at completed_at', async () => {
    api.match.mockResolvedValue(
      mk('failed', {error: 'boom', completed_at: iso(T0 + 90000)}),
    )
    vi.setSystemTime(T0 + 200000)
    await render()
    expect(q('[data-testid=phase-red]')).toBeNull()
    expect(q('[data-testid=indeterminate-bar]')).toBeNull()
    expect(text('[data-testid=elapsed]')).toContain('1:30')
    await advance(10000)
    expect(text('[data-testid=elapsed]')).toContain('1:30')
  })

  it('finishing (this side done, other still running): label only — no pulse, no heartbeat, no amber text', async () => {
    // updated_at is 5 minutes old: a finished harness has stopped writing, which must not read as "stale".
    const done = prog({phase: 'done', last_action: 'finished', updated_at: iso(T0 - 300000)})
    api.match.mockResolvedValue(mk('running', {progress: {red: done, blue: prog()}}))
    await render()
    const red = q('[data-testid=phase-red]')
    expect(red.dataset.phase).toBe('finishing')
    expect(red.className).toContain('phase-finishing')
    expect(text('[data-testid=phase-red]')).toContain('Finished — waiting for the other corner')
    expect(q('[data-testid=pulse-red]').className).not.toContain('pulse')
    expect(q('[data-testid=heartbeat-red]')).toBeNull()
    expect(red.textContent).not.toMatch(/last update|still working/)
    expect(red.querySelector('.stale')).toBeNull()
    await advance(60000) // and it never turns amber as time passes
    expect(q('[data-testid=heartbeat-red]')).toBeNull()
    expect(q('[data-testid=phase-red]').dataset.phase).toBe('finishing')
    // the other corner is unaffected
    expect(q('[data-testid=phase-blue]').dataset.phase).toBe('running')
    expect(q('[data-testid=heartbeat-blue]')).not.toBeNull()
  })

  it('terminal match without completed_at: the elapsed timer is hidden (not a made-up duration)', async () => {
    api.match.mockResolvedValue(mk('complete', {completed_at: undefined}))
    vi.setSystemTime(T0 + 200000)
    await render()
    expect(q('[data-testid=elapsed]')).not.toBeNull()
    expect(text('[data-testid=elapsed]')).toBe('')
    await advance(10000)
    expect(text('[data-testid=elapsed]')).toBe('')
  })

  it('shows the transition from starting to running as polls arrive', async () => {
    api.match
      .mockResolvedValueOnce(mk('running', {progress: {red: null, blue: null}}))
      .mockResolvedValueOnce(mk('running', {progress: {red: prog({phase: 'starting', turns: 0, last_action: 'Preparing model', updated_at: iso(T0 + 2000)}), blue: null}}))
      .mockResolvedValue(mk('running', {progress: {red: prog({updated_at: iso(T0 + 4000)}), blue: null}}))
    await render()
    expect(q('[data-testid=phase-red]').dataset.phase).toBe('starting')
    await advance(2000)
    expect(text('[data-testid=last-action-red]')).toBe('Preparing model')
    await advance(2000)
    expect(q('[data-testid=phase-red]').dataset.phase).toBe('running')
    expect(q('[data-testid=phase-blue]').dataset.phase).toBe('starting')
  })
})
