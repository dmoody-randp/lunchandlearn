import {saveSession} from './session.js'

// SPEC §9: the magic token travels in the URL fragment (#/magic?token=...) so link
// unfurlers never send it to a server. We read it, POST it to /api/auth/redeem,
// store the session in localStorage and strip the token from the URL.

export function parseMagicToken(hash) {
  const m = /^#\/magic(?:\?(.*))?$/.exec(hash || '')
  if (!m || !m[1]) return null
  const token = new URLSearchParams(m[1]).get('token')
  return token && token.trim() ? token.trim() : null
}

function stripFromUrl(win, hash) {
  const {pathname, search} = win.location
  win.history.replaceState(null, '', pathname + search + hash)
}

const inflight = new Map()

/**
 * Redeems the token found in win.location.hash, if any.
 * Resolves to {status: 'none'|'ok'|'error', error?}. The token is always removed from
 * the address bar (and history entry) once read: success -> #/arena, failure -> #/magic.
 * Concurrent calls for the same token share one request (a token is use-limited).
 */
export function consumeMagicToken({api, win = window, storage}) {
  const token = parseMagicToken(win.location.hash)
  if (!token) return Promise.resolve({status: 'none'})
  if (inflight.has(token)) return inflight.get(token)

  const p = (async () => {
    try {
      const res = await api.redeem(token)
      if (!res || !res.session) throw new Error('Server did not return a session')
      saveSession({session: res.session, expires_at: res.expires_at}, storage)
      stripFromUrl(win, '#/arena')
      return {status: 'ok'}
    } catch (e) {
      stripFromUrl(win, '#/magic')
      return {status: 'error', error: e.message || String(e)}
    } finally {
      inflight.delete(token)
    }
  })()
  inflight.set(token, p)
  return p
}
