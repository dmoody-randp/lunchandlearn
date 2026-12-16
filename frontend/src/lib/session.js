// Session storage: the opaque session string from POST /api/auth/redeem lives in
// localStorage. Listeners are notified on change so the UI can swap screens.
export const SESSION_KEY = 'llm-arena.session'

const listeners = new Set()
const notify = () => listeners.forEach(fn => fn())

function defaultStorage() {
  return typeof localStorage !== 'undefined' ? localStorage : null
}

export function loadSession(storage = defaultStorage()) {
  if (!storage) return null
  let raw
  try {
    raw = storage.getItem(SESSION_KEY)
  } catch {
    return null
  }
  if (!raw) return null
  let s = null
  try {
    s = JSON.parse(raw)
  } catch {
    s = null
  }
  const valid = s && typeof s.session === 'string' && s.session
  const exp = valid && s.expires_at ? Date.parse(s.expires_at) : NaN
  if (valid && !(exp <= Date.now())) return s
  // Corrupt or expired entry: drop it and tell the UI (useSyncExternalStore) so it swaps to the
  // access screen. Notification is deferred because loadSession runs inside React's getSnapshot,
  // where listeners must not fire synchronously.
  try {
    storage.removeItem(SESSION_KEY)
  } catch {
    // storage unavailable: nothing more to clean up
  }
  queueMicrotask(notify)
  return null
}

/** Milliseconds until the stored session expires, or null if there is none / it never expires. */
export function sessionTtlMs(storage = defaultStorage()) {
  const s = loadSession(storage)
  if (!s || !s.expires_at) return null
  const exp = Date.parse(s.expires_at)
  return Number.isNaN(exp) ? null : Math.max(0, exp - Date.now())
}

export function saveSession({session, expires_at}, storage = defaultStorage()) {
  if (storage) storage.setItem(SESSION_KEY, JSON.stringify({session, expires_at: expires_at || null}))
  notify()
}

export function clearSession(storage = defaultStorage()) {
  if (storage) storage.removeItem(SESSION_KEY)
  notify()
}

export function hasSession(storage = defaultStorage()) {
  return loadSession(storage) !== null
}

export function subscribeSession(fn) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}
