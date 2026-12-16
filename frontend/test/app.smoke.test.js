import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest'
import React, {act} from 'react'
import {createRoot} from 'react-dom/client'
import {gotoHash, waitFor} from './helpers.js'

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
    await waitFor(() => expect(el.textContent).toContain('Challenge (from task library)'))
    expect(el.querySelector('button.btn').textContent).toContain('Fight')

    for (const [hash, text] of [
      ['#/tasks', 'Add a challenge'],
      ['#/leaderboard', 'Win %'],
      ['#/history', 'Match history'],
    ]) {
      await gotoHash(hash)
      await waitFor(() => expect(el.textContent).toContain(text))
    }
    await waitFor(() => expect(el.textContent).toContain('Claude Opus 5.5'))

    const [m] = await api.matches()
    const models = await api.models()
    expect(m.verdict.winner).toMatch(/^(red|blue|draw)$/)
    await gotoHash(`#/match/${m.match_id}`)
    await waitFor(() => expect(el.textContent).toContain(m.match_id))
    await waitFor(() => expect(el.querySelector('.banner .big.disp')).not.toBeNull())

    const expectedWinner =
      m.verdict.winner === 'draw' ? 'Draw' : models.find(x => x.model_key === m[m.verdict.winner].model_key).display
    const banner = [...el.querySelectorAll('.banner')].find(b => b.textContent.match(/And the winner is|No winner/))
    expect(banner.querySelector('.big').textContent).toBe(expectedWinner)
    expect(banner.textContent).toContain(m.verdict.winner === 'draw' ? 'No winner' : 'And the winner is')
    if (m.verdict.winner !== 'draw') {
      expect(banner.querySelector('.big').className).toContain(`winner-${m.verdict.winner}`)
    }
    expect(el.textContent).toContain('Contestant X')
  })
})
