import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest'
import React, {act} from 'react'
import {createRoot} from 'react-dom/client'
import {buttonByText, click, gotoHash, setValue, waitFor} from './helpers.js'

const ACCESS = 'Access requires a magic link'
const SESSION_KEY = 'llm-arena.session'

let root
let el

function setup({mock}) {
  if (mock) vi.stubEnv('VITE_MOCK', '1')
  vi.resetModules()
  localStorage.clear()
  window.history.replaceState(null, '', '/#/arena')
  el = document.createElement('div')
  document.body.appendChild(el)
}

async function mountApp() {
  const {default: App} = await import('../src/App.jsx')
  root = createRoot(el)
  await act(async () => root.render(React.createElement(App)))
}

function teardown() {
  act(() => root.unmount())
  el.remove()
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.useRealTimers()
}

describe('Arena fight flow (mock API)', () => {
  beforeEach(async () => {
    setup({mock: true})
    const {api} = await import('../src/lib/client.js')
    const {saveSession} = await import('../src/lib/session.js')
    saveSession(await api.redeem('demo'))
    await mountApp()
    await waitFor(() => expect(el.querySelector('#blue option')).not.toBeNull())
  })
  afterEach(teardown)

  const fightBtn = () => buttonByText(el, /Fight|Entering/)

  it('clicking Fight creates the match and navigates to #/match/<id>', async () => {
    expect(fightBtn().disabled).toBe(false)
    await click(fightBtn())
    await waitFor(() => expect(window.location.hash).toMatch(/^#\/match\/m-[0-9a-f]{12}$/))
    const id = window.location.hash.split('/')[2]
    await waitFor(() => expect(el.textContent).toContain(id))
    expect(el.textContent).not.toContain('Challenge (from task library)')
  })

  it('red === blue disables the button and shows the hint', async () => {
    await setValue(el.querySelector('#blue'), el.querySelector('#red').value)
    expect(fightBtn().disabled).toBe(true)
    expect(el.textContent).toContain('Pick two different models.')
    await click(fightBtn())
    expect(window.location.hash).toBe('#/arena')
    await setValue(el.querySelector('#blue'), 'nova-pro')
    expect(fightBtn().disabled).toBe(false)
    expect(el.textContent).not.toContain('Pick two different models.')
  })

  it('a createMatch rejection shows the error and re-enables the button', async () => {
    const {api} = await import('../src/lib/client.js')
    let reject
    vi.spyOn(api, 'createMatch').mockImplementation(() => new Promise((_, rej) => { reject = rej }))
    await click(fightBtn())
    expect(fightBtn().disabled).toBe(true) // busy while the request is in flight
    expect(fightBtn().textContent).toContain('Entering the ring')
    await act(async () => reject(Object.assign(new Error('unknown task_id'), {status: 400})))
    expect(el.textContent).toContain('unknown task_id')
    expect(fightBtn().disabled).toBe(false)
    expect(fightBtn().textContent).toContain('Fight')
    expect(window.location.hash).toBe('#/arena')
  })
})

describe('magic link at app level (mock API)', () => {
  beforeEach(() => setup({mock: true}))
  afterEach(teardown)

  it('#/magic?token=demo redeems, strips the token and renders the arena', async () => {
    window.history.replaceState(null, '', '/#/magic?token=demo')
    await mountApp()
    await waitFor(() => expect(el.textContent).toContain('Challenge (from task library)'))
    expect(window.location.hash).toBe('#/arena')
    expect(window.location.href).not.toContain('token=')
    expect(JSON.parse(localStorage.getItem(SESSION_KEY)).session).toMatch(/^mock\./)
    expect(el.textContent).not.toContain(ACCESS)
    expect(buttonByText(el, /Sign out/)).toBeTruthy()
  })

  it('a rejected token shows "could not be redeemed" on the access screen', async () => {
    window.history.replaceState(null, '', '/#/magic?token=expired')
    await mountApp()
    await waitFor(() => expect(el.textContent).toContain('Magic link could not be redeemed: invalid or expired token'))
    expect(el.textContent).toContain(ACCESS)
    expect(window.location.hash).toBe('#/magic')
    expect(localStorage.getItem(SESSION_KEY)).toBeNull()
  })

  it('#/magic with no token shows the access screen when signed out', async () => {
    window.history.replaceState(null, '', '/#/magic')
    await mountApp()
    expect(el.textContent).toContain(ACCESS)
    expect(el.textContent).not.toContain('could not be redeemed')
  })

  it('with a valid session, a bad link does not claim access is required', async () => {
    const {api} = await import('../src/lib/client.js')
    const {saveSession} = await import('../src/lib/session.js')
    saveSession(await api.redeem('demo'))
    window.history.replaceState(null, '', '/#/magic?token=expired')
    await mountApp()
    await waitFor(() => expect(el.textContent).toContain('could not be redeemed'))
    expect(el.textContent).toContain('You are signed in')
    expect(el.textContent).toContain('existing session is still active')
    expect(el.textContent).not.toContain(ACCESS)
    expect(el.querySelector('a[href="#/arena"]')).not.toBeNull()
    expect(localStorage.getItem(SESSION_KEY)).not.toBeNull()
  })

  it('with a valid session, #/magic without a token is neutral too', async () => {
    const {api} = await import('../src/lib/client.js')
    const {saveSession} = await import('../src/lib/session.js')
    saveSession(await api.redeem('demo'))
    window.history.replaceState(null, '', '/#/magic')
    await mountApp()
    expect(el.textContent).toContain('You are signed in')
    expect(el.textContent).not.toContain(ACCESS)
  })
})

describe('session lifecycle at app level (stubbed fetch, non-mock)', () => {
  beforeEach(() => setup({mock: false}))
  afterEach(teardown)

  const json = (status, body) => new Response(JSON.stringify(body), {status})

  it('a 401 from any API call clears the session and swaps to the access screen', async () => {
    const f = vi.fn(async () => json(401, {error: 'unauthorized'}))
    vi.stubGlobal('fetch', f)
    localStorage.setItem(SESSION_KEY, JSON.stringify({session: 'stale.token', expires_at: null}))
    await mountApp()
    await waitFor(() => expect(el.textContent).toContain(ACCESS))
    expect(f).toHaveBeenCalled()
    expect(f.mock.calls[0][1].headers.Authorization).toBe('Bearer stale.token')
    expect(localStorage.getItem(SESSION_KEY)).toBeNull()
    expect(buttonByText(el, /Sign out/)).toBeUndefined() // nav is hidden when signed out
  })

  it('the Sign out button clears the session and shows the access screen', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(200, [])))
    localStorage.setItem(SESSION_KEY, JSON.stringify({session: 'good.token', expires_at: null}))
    await mountApp()
    await waitFor(() => expect(buttonByText(el, /Sign out/)).toBeTruthy())
    expect(el.textContent).not.toContain(ACCESS)
    await click(buttonByText(el, /Sign out/))
    expect(el.textContent).toContain(ACCESS)
    expect(localStorage.getItem(SESSION_KEY)).toBeNull()
    expect(buttonByText(el, /Sign out/)).toBeUndefined()
  })

  it('an expiring session swaps to the access screen without any user action', async () => {
    vi.useFakeTimers({toFake: ['setTimeout', 'clearTimeout', 'Date']})
    vi.stubGlobal('fetch', vi.fn(async () => json(200, [])))
    localStorage.setItem(SESSION_KEY, JSON.stringify({session: 'short.lived', expires_at: new Date(Date.now() + 60000).toISOString()}))
    await mountApp()
    await act(async () => { await vi.advanceTimersByTimeAsync(30000) })
    expect(el.textContent).not.toContain(ACCESS)
    await act(async () => { await vi.advanceTimersByTimeAsync(31000) })
    expect(el.textContent).toContain(ACCESS)
    expect(localStorage.getItem(SESSION_KEY)).toBeNull()
  })

  it('a corrupt stored session is treated as signed out', async () => {
    localStorage.setItem(SESSION_KEY, '{not json')
    await mountApp()
    expect(el.textContent).toContain(ACCESS)
    expect(localStorage.getItem(SESSION_KEY)).toBeNull()
  })

  it('a malformed match hash does not crash the app (falls back to the arena)', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(200, [])))
    localStorage.setItem(SESSION_KEY, JSON.stringify({session: 'good.token', expires_at: null}))
    window.history.replaceState(null, '', '/#/match/%E0%A4%A')
    await mountApp()
    await waitFor(() => expect(el.textContent).toContain('Challenge (from task library)'))
    await gotoHash('#/match/%')
    expect(el.textContent).toContain('Challenge (from task library)')
  })
})
