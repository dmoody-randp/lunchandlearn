import {beforeEach, describe, expect, it, vi} from 'vitest'
import {clearSession, hasSession, loadSession, saveSession, SESSION_KEY, sessionTtlMs, subscribeSession} from '../src/lib/session.js'

const flushMicrotasks = () => new Promise(r => setTimeout(r, 0))

describe('session storage', () => {
  beforeEach(() => localStorage.clear())

  it('returns null for corrupt JSON / wrong shapes and removes the entry', async () => {
    for (const raw of ['{not json', '[]', '{"session":123}', '{"session":""}', 'null']) {
      localStorage.setItem(SESSION_KEY, raw)
      expect(loadSession()).toBeNull()
      expect(localStorage.getItem(SESSION_KEY)).toBeNull()
    }
    await flushMicrotasks()
  })

  it('notifies subscribers when it drops an expired entry', async () => {
    const fn = vi.fn()
    const off = subscribeSession(fn)
    localStorage.setItem(SESSION_KEY, JSON.stringify({session: 's', expires_at: new Date(Date.now() - 1000).toISOString()}))
    expect(hasSession()).toBe(false)
    expect(localStorage.getItem(SESSION_KEY)).toBeNull()
    await flushMicrotasks()
    expect(fn).toHaveBeenCalledTimes(1)
    // nothing stored any more -> reading again must not notify again
    expect(hasSession()).toBe(false)
    await flushMicrotasks()
    expect(fn).toHaveBeenCalledTimes(1)
    off()
  })

  it('notifies subscribers when it drops a corrupt entry, but not when nothing is stored', async () => {
    const fn = vi.fn()
    const off = subscribeSession(fn)
    expect(loadSession()).toBeNull()
    await flushMicrotasks()
    expect(fn).not.toHaveBeenCalled()
    localStorage.setItem(SESSION_KEY, '{oops')
    loadSession()
    await flushMicrotasks()
    expect(fn).toHaveBeenCalledTimes(1)
    off()
  })

  it('does not notify (or remove) for a valid session; save/clear notify synchronously', async () => {
    const fn = vi.fn()
    const off = subscribeSession(fn)
    saveSession({session: 'ok', expires_at: new Date(Date.now() + 60000).toISOString()})
    expect(fn).toHaveBeenCalledTimes(1)
    expect(hasSession()).toBe(true)
    await flushMicrotasks()
    expect(fn).toHaveBeenCalledTimes(1)
    clearSession()
    expect(fn).toHaveBeenCalledTimes(2)
    expect(loadSession()).toBeNull()
    off()
    saveSession({session: 'x'})
    expect(fn).toHaveBeenCalledTimes(2) // unsubscribed
  })

  it('sessionTtlMs reports the time left, or null without an expiry', () => {
    expect(sessionTtlMs()).toBeNull()
    saveSession({session: 'x', expires_at: null})
    expect(sessionTtlMs()).toBeNull()
    saveSession({session: 'x', expires_at: new Date(Date.now() + 5000).toISOString()})
    const ttl = sessionTtlMs()
    expect(ttl).toBeGreaterThan(3000)
    expect(ttl).toBeLessThanOrEqual(5000)
  })
})
