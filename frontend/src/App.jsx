import React, {useEffect, useState, useSyncExternalStore} from 'react'
import {MOCK} from './lib/client.js'
import {parseRoute, navigate, TABS} from './lib/router.js'
import {clearSession, hasSession, loadSession, sessionTtlMs, subscribeSession} from './lib/session.js'
import {AccessRequired, Magic} from './screens/Access.jsx'
import Arena from './screens/Arena.jsx'
import History from './screens/History.jsx'
import Leaderboard from './screens/Leaderboard.jsx'
import Match from './screens/Match.jsx'
import Tasks from './screens/Tasks.jsx'

export default function App() {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash))
  const authed = useSyncExternalStore(subscribeSession, () => hasSession())

  useEffect(() => {
    const onHash = () => setRoute(parseRoute(window.location.hash))
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  // Expire the session reactively while the tab sits idle: re-check when it is due
  // (loadSession drops the expired entry and notifies subscribers).
  useEffect(() => {
    if (!authed) return undefined
    const ttl = sessionTtlMs()
    if (ttl === null) return undefined
    const timer = setTimeout(() => loadSession(), Math.min(ttl + 50, 2 ** 31 - 1))
    return () => clearTimeout(timer)
  }, [authed])

  const active = route.name === 'match' ? 'history' : route.name
  let body
  if (route.name === 'magic') body = <Magic onDone={() => setRoute(parseRoute(window.location.hash))} />
  else if (!authed) body = <AccessRequired />
  else if (route.name === 'match') body = <Match key={route.id} id={route.id} initialFilter={route.query.transcript} />
  else if (route.name === 'tasks') body = <Tasks />
  else if (route.name === 'leaderboard') body = <Leaderboard />
  else if (route.name === 'history') body = <History />
  else body = <Arena />

  return (
    <div>
      <div className="hazard" />
      <header className="top">
        <div>
          <div className="logo disp">
            LLM <span>ARENA</span>
          </div>
          <div className="sub">Model combat league{MOCK ? ' · mock data' : ''}</div>
        </div>
        {authed && (
          <nav>
            {TABS.map(([k, l]) => (
              <button key={k} className={active === k ? 'on' : ''} onClick={() => navigate('#/' + k)}>
                {l}
              </button>
            ))}
            <button className="signout" onClick={() => clearSession()}>
              Sign out
            </button>
          </nav>
        )}
      </header>
      <div className="hazard" />
      <main>
        {MOCK && <div className="note">Mock mode (VITE_MOCK=1): all data is simulated in the browser; no backend is called.</div>}
        {body}
      </main>
    </div>
  )
}
