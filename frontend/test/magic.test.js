import {beforeEach, describe, expect, it, vi} from 'vitest'
import {createClient} from '../src/lib/api.js'
import {consumeMagicToken, parseMagicToken} from '../src/lib/magic.js'
import {loadSession} from '../src/lib/session.js'

const TOKEN = 'abc_DEF-123'

function setHash(hash) {
  window.history.replaceState(null, '', '/' + hash)
}

describe('parseMagicToken', () => {
  it('reads the token from the fragment', () => {
    expect(parseMagicToken(`#/magic?token=${TOKEN}`)).toBe(TOKEN)
  })
  it('returns null for other routes or missing tokens', () => {
    expect(parseMagicToken('#/arena')).toBeNull()
    expect(parseMagicToken('#/magic')).toBeNull()
    expect(parseMagicToken('#/magic?token=')).toBeNull()
    expect(parseMagicToken('')).toBeNull()
  })
})

describe('consumeMagicToken (magic-link redeem flow)', () => {
  beforeEach(() => {
    localStorage.clear()
    setHash('')
  })

  it('POSTs the token to /api/auth/redeem, stores the session, and removes the token from the URL', async () => {
    setHash(`#/magic?token=${TOKEN}`)
    expect(window.location.href).toContain(TOKEN)
    const f = vi.fn(async () =>
      new Response(JSON.stringify({session: 'p.sig', expires_at: '2999-01-01T00:00:00Z'}), {status: 200}),
    )
    const api = createClient({fetchImpl: f})

    const res = await consumeMagicToken({api})

    expect(res).toEqual({status: 'ok'})
    const [url, init] = f.mock.calls[0]
    expect(url).toBe('/api/auth/redeem')
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body)).toEqual({token: TOKEN})
    expect(init.headers.Authorization).toBeUndefined()
    expect(loadSession()).toMatchObject({session: 'p.sig', expires_at: '2999-01-01T00:00:00Z'})
    expect(window.location.href).not.toContain(TOKEN)
    expect(window.location.hash).toBe('#/arena')
  })

  it('shares one request when called twice for the same token', async () => {
    setHash(`#/magic?token=${TOKEN}`)
    const f = vi.fn(async () => new Response(JSON.stringify({session: 's', expires_at: null}), {status: 200}))
    const api = createClient({fetchImpl: f})
    await Promise.all([consumeMagicToken({api}), consumeMagicToken({api})])
    expect(f).toHaveBeenCalledOnce()
  })

  it('on a rejected token stores nothing but still removes the token from the URL', async () => {
    setHash(`#/magic?token=${TOKEN}`)
    const api = createClient({fetchImpl: async () => new Response(JSON.stringify({error: 'expired'}), {status: 401})})
    const res = await consumeMagicToken({api})
    expect(res).toEqual({status: 'error', error: 'expired'})
    expect(loadSession()).toBeNull()
    expect(window.location.href).not.toContain(TOKEN)
    expect(window.location.hash).toBe('#/magic')
  })

  it('does nothing when there is no token', async () => {
    setHash('#/arena')
    const f = vi.fn()
    expect(await consumeMagicToken({api: createClient({fetchImpl: f})})).toEqual({status: 'none'})
    expect(f).not.toHaveBeenCalled()
  })

  it('reports a network failure (status 0) as an error and still strips the token', async () => {
    setHash(`#/magic?token=${TOKEN}`)
    const api = createClient({fetchImpl: async () => { throw new Error('offline') }})
    const res = await consumeMagicToken({api})
    expect(res.status).toBe('error')
    expect(res.error).toMatch(/Network error: offline/)
    expect(loadSession()).toBeNull()
    expect(window.location.href).not.toContain(TOKEN)
    expect(window.location.hash).toBe('#/magic')
  })

  it('treats a 200 without a session as an error and stores nothing', async () => {
    setHash(`#/magic?token=${TOKEN}`)
    const api = createClient({fetchImpl: async () => new Response(JSON.stringify({expires_at: '2999-01-01T00:00:00Z'}), {status: 200})})
    const res = await consumeMagicToken({api})
    expect(res).toEqual({status: 'error', error: 'Server did not return a session'})
    expect(loadSession()).toBeNull()
    expect(window.location.hash).toBe('#/magic')
  })
})
