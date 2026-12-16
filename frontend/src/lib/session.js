// Session storage: the opaque session string from POST /api/auth/redeem lives in
// localStorage. Listeners are notified on change so the UI can swap screens.
export const SESSION_KEY = 'llm-arena.session'

const listeners = new Set()

function defaultStorage() {
  return typeof localStorage !== 'undefined' ? localStorage : null
}

export function loadSession(storage = defaultStorage()) {
  if (!storage) return null
  try {
    const raw = storage.getItem(SESSION_KEY)
    if (!raw) return null
    const s = JSON.parse(raw)
    if (!s || typeof s.session !== 'string' || !s.session) return null
    if (s.expires_at) {
      const exp = Date.parse(s.expires_at)
      if (!Number.isNaN(exp) && exp <= Date.now()) {
        storage.removeItem(SESSION_KEY)
        return null
      }
    }
    return s
  } catch {
    return null
  }
}

export function saveSession({session, expires_at}, storage = defaultStorage()) {
  if (storage) storage.setItem(SESSION_KEY, JSON.stringify({session, expires_at: expires_at || null}))
  listeners.forEach(fn => fn())
}

export function clearSession(storage = defaultStorage()) {
  if (storage) storage.removeItem(SESSION_KEY)
  listeners.forEach(fn => fn())
}

export function hasSession(storage = defaultStorage()) {
  return loadSession(storage) !== null
}

export function subscribeSession(fn) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}
