import {afterEach, beforeAll, beforeEach, describe, expect, it, vi} from 'vitest'
import React, {act} from 'react'
import {createRoot} from 'react-dom/client'
import {ApiError, createClient} from '../src/lib/api.js'
import {createMockFetch, MOCK_FAIL_MARKER} from '../src/lib/mock.js'
import {saveSession} from '../src/lib/session.js'
import {buttonByText, click} from './helpers.js'

const api = vi.hoisted(() => ({match: vi.fn(), transcript: vi.fn(), models: vi.fn(), task: vi.fn()}))
vi.mock('../src/lib/client.js', () => ({api, MOCK: false}))

const {default: Match} = await import('../src/screens/Match.jsx')

const base = id => ({
  match_id: id,
  task_id: 't-1',
  task_name: 'Task of ' + id,
  red: {model_key: 'ergo'},
  blue: {model_key: 'opus-5-5'},
  judge: {model_key: 'opus-5-5', mode: 'single'},
  error: null,
})
const mk = (id, status, extra = {}) => ({...base(id), status, ...extra})
const complete = id =>
  mk(id, 'complete', {
    verdict: {winner: 'red', judge_model_key: 'opus-5-5', mode: 'single', blinding: {X: 'red', Y: 'blue'}, total: {red: 80, blue: 60}},
    elo_delta: {red: 8, blue: -8},
  })

const advance = ms => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

describe('Match polling state machine', () => {
  let root
  let el
  const render = (props = {id: 'm1'}) => act(async () => root.render(React.createElement(Match, props)))

  beforeEach(() => {
    vi.useFakeTimers()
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

  it.each(['complete', 'failed'])('keeps polling while running and stops once the match is %s', async terminal => {
    api.match
      .mockResolvedValueOnce(mk('m1', 'queued'))
      .mockResolvedValueOnce(mk('m1', 'running'))
      .mockResolvedValue(terminal === 'complete' ? complete('m1') : mk('m1', 'failed', {error: 'boom'}))
    await render()
    expect(api.match).toHaveBeenCalledTimes(1)
    await advance(2000)
    expect(api.match).toHaveBeenCalledTimes(2)
    await advance(2000)
    expect(api.match).toHaveBeenCalledTimes(3)
    expect(el.textContent).toContain(terminal === 'complete' ? 'And the winner is' : 'Match failed')
    await advance(20000)
    expect(api.match).toHaveBeenCalledTimes(3)
  })

  it('a 404 stops polling and shows the error', async () => {
    api.match.mockRejectedValue(new ApiError('match not found', 404))
    await render()
    expect(el.textContent).toContain('match not found')
    await advance(20000)
    expect(api.match).toHaveBeenCalledTimes(1)
  })

  it('a transient 500 keeps polling and recovers', async () => {
    api.match
      .mockRejectedValueOnce(new ApiError('Request failed (500)', 500))
      .mockRejectedValueOnce(new ApiError('Network error: offline', 0))
      .mockResolvedValue(mk('m1', 'running'))
    await render()
    expect(el.textContent).toContain('Request failed (500)')
    await advance(2000)
    expect(api.match).toHaveBeenCalledTimes(2)
    expect(el.textContent).toContain('Network error: offline')
    await advance(2000)
    expect(api.match).toHaveBeenCalledTimes(3)
    expect(el.textContent).toContain('Task of m1')
    expect(el.textContent).not.toContain('Network error')
    await advance(2000)
    expect(api.match).toHaveBeenCalledTimes(4) // still polling while running
  })

  it('a transient error after data was loaded keeps the last match on screen and keeps polling', async () => {
    api.match
      .mockResolvedValueOnce(mk('m1', 'running'))
      .mockRejectedValueOnce(new ApiError('Request failed (500)', 500))
      .mockResolvedValue(mk('m1', 'running'))
    await render()
    await advance(2000)
    expect(el.textContent).toContain('Task of m1')
    expect(el.textContent).toContain('Request failed (500)')
    await advance(2000)
    expect(el.textContent).not.toContain('Request failed (500)')
    expect(api.match).toHaveBeenCalledTimes(3)
  })

  it('does not fetch transcripts while queued, then fetches both sides', async () => {
    api.match.mockResolvedValueOnce(mk('m1', 'queued')).mockResolvedValue(mk('m1', 'running'))
    await render()
    await advance(1000)
    expect(api.transcript).not.toHaveBeenCalled()
    await advance(1000)
    expect(api.transcript.mock.calls.map(c => c.join(':')).sort()).toEqual(['m1:blue', 'm1:red'])
  })

  it('changing the id stops the previous loop and ignores its late response', async () => {
    let resolveA
    api.match.mockImplementation(id => {
      if (id === 'a') return new Promise(r => { resolveA = () => r(mk('a', 'running')) })
      return Promise.resolve(mk('b', 'running'))
    })
    await render({id: 'a'})
    expect(api.match).toHaveBeenCalledWith('a')
    await render({id: 'b'})
    expect(el.textContent).toContain('Task of b')
    // the stale request for "a" resolves after we navigated away
    await act(async () => resolveA())
    expect(el.textContent).toContain('Task of b')
    expect(el.textContent).not.toContain('Task of a')
    expect(api.transcript.mock.calls.every(c => c[0] === 'b')).toBe(true)
    api.match.mockClear()
    await advance(6000)
    const ids = new Set(api.match.mock.calls.map(c => c[0]))
    expect(ids).toEqual(new Set(['b']))
  })

  it('unmounting stops the loop', async () => {
    api.match.mockResolvedValue(mk('m1', 'running'))
    await render()
    act(() => root.unmount())
    api.match.mockClear()
    await advance(10000)
    expect(api.match).not.toHaveBeenCalled()
    root = createRoot(el) // so afterEach can unmount
  })

  it('syncs the transcript filter when initialFilter changes', async () => {
    api.match.mockResolvedValue(mk('m1', 'running'))
    const active = () => el.querySelector('.tabs button.on')?.textContent
    await render({id: 'm1', initialFilter: 'red'})
    expect(active()).toBe('red')
    await render({id: 'm1', initialFilter: 'blue'})
    expect(active()).toBe('blue')
    await render({id: 'm1', initialFilter: undefined})
    expect(active()).toBe('all')
    // a manual choice is kept until the prop changes again
    await click(buttonByText(el, /^red$/))
    expect(active()).toBe('red')
    await render({id: 'm1', initialFilter: 'bogus'})
    expect(active()).toBe('all')
  })
})

describe('failed match rendering (mock scenario)', () => {
  let failedMatch
  beforeAll(async () => {
    localStorage.clear()
    let clock = Date.now()
    const mock = createClient({fetchImpl: createMockFetch({now: () => clock})})
    saveSession(await mock.redeem('demo'))
    const task = await mock.createTask({
      name: `Doomed ${MOCK_FAIL_MARKER}`, type: 'coding', difficulty: 'easy', prompt: 'p', tools: ['files'],
    })
    const m = await mock.createMatch({task_id: task.task_id, red: 'ergo', blue: 'opus-5-5', judge_model_key: 'opus-5-5', judge_mode: 'single'})
    clock += 120000
    failedMatch = await mock.match(m.match_id)
    localStorage.clear()
  })

  it('the mock produces a failed match without a verdict and with a crashed side', () => {
    expect(failedMatch.status).toBe('failed')
    expect(failedMatch.verdict).toBeUndefined()
    expect(failedMatch.error).toMatch(/crashed/)
    expect(failedMatch.results.blue).toMatchObject({status: 'error', error: expect.stringContaining('137')})
    expect(failedMatch.results.red.status).toBe('finished')
  })

  it("shows the 'Match failed' banner, the error, and the 'Ended:' line for the crashed fighter", async () => {
    vi.useFakeTimers()
    api.match.mockReset().mockResolvedValue(failedMatch)
    api.transcript.mockReset().mockResolvedValue([])
    api.models.mockReset().mockResolvedValue([])
    api.task.mockReset().mockResolvedValue(null)
    const el = document.createElement('div')
    document.body.appendChild(el)
    const root = createRoot(el)
    await act(async () => root.render(React.createElement(Match, {id: failedMatch.match_id})))
    expect(el.textContent).toContain('Match failed')
    expect(el.textContent).toContain(failedMatch.error)
    expect(el.textContent).toContain('Ended: error — harness container exited with code 137')
    expect(el.textContent.match(/Ended:/g)).toHaveLength(1) // the finished fighter has no Ended line
    expect(el.textContent).not.toContain('And the winner is')
    act(() => root.unmount())
    el.remove()
    vi.useRealTimers()
  })
})
