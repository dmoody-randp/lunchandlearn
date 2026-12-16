import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest'
import React, {act} from 'react'
import {createRoot} from 'react-dom/client'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const settle = async (ms = 400) => {
  await act(async () => {
    await new Promise(r => setTimeout(r, ms))
  })
}

describe('App in mock mode (smoke)', () => {
  let root
  let el
  beforeEach(() => {
    vi.stubEnv('VITE_MOCK', '1')
    vi.resetModules()
    localStorage.clear()
    window.history.replaceState(null, '', '/#/arena')
    el = document.createElement('div')
    document.body.appendChild(el)
  })
  afterEach(() => {
    act(() => root.unmount())
    el.remove()
    vi.unstubAllEnvs()
  })

  async function mount() {
    const {api} = await import('../src/lib/client.js')
    const {saveSession} = await import('../src/lib/session.js')
    const {default: App} = await import('../src/App.jsx')
    saveSession(await api.redeem('demo'))
    root = createRoot(el)
    await act(async () => root.render(React.createElement(App)))
    return {api}
  }

  it('shows the access screen without a session', async () => {
    const {default: App} = await import('../src/App.jsx')
    root = createRoot(el)
    await act(async () => root.render(React.createElement(App)))
    expect(el.textContent).toContain('Access requires a magic link')
  })

  it('renders arena, tasks, leaderboard, history and a match view', async () => {
    const {api} = await mount()
    await settle()
    expect(el.textContent).toContain('Challenge (from task library)')
    expect(el.querySelector('button.btn').textContent).toContain('Fight')

    for (const [hash, text] of [
      ['#/tasks', 'Add a challenge'],
      ['#/leaderboard', 'Win %'],
      ['#/history', 'Match history'],
    ]) {
      await act(async () => {
        window.location.hash = hash
        window.dispatchEvent(new HashChangeEvent('hashchange'))
      })
      await settle()
      expect(el.textContent).toContain(text)
    }
    expect(el.textContent).toContain('Claude Opus 5.5')

    const [m] = await api.matches()
    await act(async () => {
      window.location.hash = `#/match/${m.match_id}`
      window.dispatchEvent(new HashChangeEvent('hashchange'))
    })
    await settle(600)
    expect(el.textContent).toContain(m.match_id)
    expect(el.textContent).toMatch(/And the winner is|No winner/)
    expect(el.textContent).toContain('Contestant X')
  })
})
