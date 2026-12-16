import {beforeEach, describe, expect, it, vi} from 'vitest'
import {ApiError, createClient} from '../src/lib/api.js'
import {loadSession, saveSession, SESSION_KEY} from '../src/lib/session.js'

function jsonRes(status, body) {
  return new Response(body === undefined ? '' : JSON.stringify(body), {status})
}

describe('API client', () => {
  beforeEach(() => localStorage.clear())

  it('calls relative /api paths with the bearer session', async () => {
    saveSession({session: 'sess.123', expires_at: null})
    const f = vi.fn(async () => jsonRes(200, [{task_id: 't-1'}]))
    const api = createClient({fetchImpl: f})
    expect(await api.tasks()).toEqual([{task_id: 't-1'}])
    const [url, init] = f.mock.calls[0]
    expect(url).toBe('/api/tasks')
    expect(init.method).toBe('GET')
    expect(init.headers.Authorization).toBe('Bearer sess.123')
  })

  it('honours a base override (VITE_API_BASE) and unwraps wrapped lists', async () => {
    const f = vi.fn(async () => jsonRes(200, {matches: [{match_id: 'm-1'}]}))
    const api = createClient({base: 'https://x.example/api/', fetchImpl: f})
    expect(await api.matches()).toEqual([{match_id: 'm-1'}])
    expect(f.mock.calls[0][0]).toBe('https://x.example/api/matches')
  })

  it('POSTs JSON bodies for the SPEC §8 write endpoints', async () => {
    saveSession({session: 's', expires_at: null})
    const f = vi.fn(async () => jsonRes(200, {match_id: 'm-1'}))
    const api = createClient({fetchImpl: f})
    await api.createMatch({task_id: 't-1', red: 'ergo', blue: 'opus-5-5', judge_model_key: 'opus-5-5', judge_mode: 'single'})
    const [url, init] = f.mock.calls[0]
    expect(url).toBe('/api/matches')
    expect(init.method).toBe('POST')
    expect(init.headers['Content-Type']).toBe('application/json')
    expect(JSON.parse(init.body)).toMatchObject({task_id: 't-1', red: 'ergo', blue: 'opus-5-5'})
  })

  it('builds match / transcript URLs', async () => {
    const f = vi.fn(async () => jsonRes(200, []))
    const api = createClient({fetchImpl: f})
    await api.match('m-abc')
    await api.transcript('m-abc', 'red')
    await api.leaderboard()
    await api.models()
    expect(f.mock.calls.map(c => c[0])).toEqual([
      '/api/matches/m-abc',
      '/api/matches/m-abc/transcript/red',
      '/api/leaderboard',
      '/api/models',
    ])
  })

  it('on 401 clears the session, notifies, and throws ApiError', async () => {
    saveSession({session: 'stale', expires_at: null})
    const onUnauthorized = vi.fn()
    const api = createClient({fetchImpl: async () => jsonRes(401, {error: 'unauthorized'}), onUnauthorized})
    await expect(api.tasks()).rejects.toMatchObject({name: 'ApiError', status: 401, message: 'unauthorized'})
    expect(onUnauthorized).toHaveBeenCalledOnce()
    expect(localStorage.getItem(SESSION_KEY)).toBeNull()
  })

  it('does not send Authorization to redeem and does not treat its 401 as a lost session', async () => {
    saveSession({session: 'keep', expires_at: null})
    const f = vi.fn(async () => jsonRes(401, {error: 'bad token'}))
    const api = createClient({fetchImpl: f})
    await expect(api.redeem('tok')).rejects.toBeInstanceOf(ApiError)
    expect(f.mock.calls[0][1].headers.Authorization).toBeUndefined()
    expect(loadSession()).not.toBeNull()
  })

  it('surfaces server error messages and network failures', async () => {
    const bad = createClient({fetchImpl: async () => jsonRes(400, {error: 'red and blue must differ'})})
    await expect(bad.createMatch({})).rejects.toMatchObject({status: 400, message: 'red and blue must differ'})
    const down = createClient({fetchImpl: async () => { throw new Error('boom') }})
    await expect(down.health()).rejects.toMatchObject({status: 0})
  })

  it('ignores expired stored sessions', () => {
    saveSession({session: 'old', expires_at: new Date(Date.now() - 1000).toISOString()})
    expect(loadSession()).toBeNull()
  })

  it('turns an HTML 502 gateway page into a generic ApiError with the status', async () => {
    const api = createClient({
      fetchImpl: async () => new Response('<html><body>502 Bad Gateway</body></html>', {status: 502}),
    })
    await expect(api.tasks()).rejects.toMatchObject({name: 'ApiError', status: 502, message: 'Request failed (502)'})
  })

  it('a 200 with a non-JSON body resolves to null (lists become []) — current behavior, not an error', async () => {
    const api = createClient({fetchImpl: async () => new Response('OK, not json', {status: 200})})
    expect(await api.health()).toBeNull()
    expect(await api.tasks()).toEqual([])
    expect(await api.leaderboard()).toEqual([])
  })

  it('reports a failure while reading the response body as a network error (status 0)', async () => {
    const res = {status: 200, ok: true, text: async () => { throw new Error('stream reset') }}
    const api = createClient({fetchImpl: async () => res})
    await expect(api.health()).rejects.toMatchObject({name: 'ApiError', status: 0, message: expect.stringContaining('stream reset')})
  })

  it('an empty error body falls back to the status message', async () => {
    const api = createClient({fetchImpl: async () => new Response('', {status: 503})})
    await expect(api.models()).rejects.toMatchObject({status: 503, message: 'Request failed (503)'})
  })
})
