import {loadSession, clearSession} from './session.js'

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export const DEFAULT_BASE = '/api'

/**
 * @typedef {{model_key:string, display:string, bedrock_id:string, price_in:number, price_out:number,
 *   elo:number, wins:number, losses:number, draws:number, matches:number, win_pct:number, updated_at:string}} ModelRating
 * GET /models and GET /leaderboard return a BARE ARRAY of ModelRating (leaderboard sorted by elo desc).
 * GET /tasks, /matches and /matches/{id}/transcript/{side} also return bare arrays.
 * GET /matches omits verdict.raw_judgements and results.*.final_answer / kpis.check_output;
 * GET /matches/{id} has everything. POST /matches answers 400 {"error": "..."} for an unknown
 * task_id / model key or red == blue.
 */

// Lists are bare arrays per the API; a wrapped object is tolerated defensively.
export function unwrapList(data, ...keys) {
  if (Array.isArray(data)) return data
  if (data && typeof data === 'object') {
    for (const k of keys) if (Array.isArray(data[k])) return data[k]
  }
  return []
}

/**
 * API client for SPEC §8. `base` defaults to the relative `/api` (same origin via
 * CloudFront) and can be overridden with VITE_API_BASE for local dev.
 * A 401 on an authenticated route clears the stored session and fires onUnauthorized.
 */
export function createClient({
  base = DEFAULT_BASE,
  fetchImpl,
  storage,
  onUnauthorized,
} = {}) {
  const root = String(base).replace(/\/+$/, '')
  const doFetch = (...args) => (fetchImpl || globalThis.fetch).apply(globalThis, args)

  async function request(method, path, {body, auth = true} = {}) {
    const headers = {Accept: 'application/json'}
    if (body !== undefined) headers['Content-Type'] = 'application/json'
    if (auth) {
      const s = loadSession(storage)
      if (s) headers.Authorization = `Bearer ${s.session}`
    }
    let res
    let text
    try {
      res = await doFetch(root + path, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
      })
      // Reading the body can fail mid-stream too; treat it like any other network failure.
      text = await res.text()
    } catch (e) {
      throw new ApiError(`Network error: ${e.message || e}`, 0)
    }
    let data = null
    if (text) {
      try {
        data = JSON.parse(text)
      } catch {
        data = null
      }
    }
    if (res.status === 401 && auth) {
      clearSession(storage)
      if (onUnauthorized) onUnauthorized()
    }
    if (!res.ok) {
      const msg = (data && data.error) || `Request failed (${res.status})`
      throw new ApiError(msg, res.status)
    }
    return data
  }

  const enc = encodeURIComponent
  return {
    health: () => request('GET', '/health', {auth: false}),
    redeem: token => request('POST', '/auth/redeem', {body: {token}, auth: false}),
    models: async () => unwrapList(await request('GET', '/models'), 'models'),
    tasks: async () => unwrapList(await request('GET', '/tasks'), 'tasks', 'items'),
    task: id => request('GET', `/tasks/${enc(id)}`),
    createTask: payload => request('POST', '/tasks', {body: payload}),
    createMatch: payload => request('POST', '/matches', {body: payload}),
    matches: async () => unwrapList(await request('GET', '/matches'), 'matches', 'items'),
    match: id => request('GET', `/matches/${enc(id)}`),
    transcript: async (id, side) =>
      unwrapList(await request('GET', `/matches/${enc(id)}/transcript/${enc(side)}`), 'events', 'transcript', 'items'),
    leaderboard: async () => unwrapList(await request('GET', '/leaderboard'), 'leaderboard', 'ratings', 'items'),
  }
}
