import React, {useEffect, useState, useSyncExternalStore} from 'react'
import {api} from '../lib/client.js'
import {consumeMagicToken, parseMagicToken} from '../lib/magic.js'
import {hasSession, subscribeSession} from '../lib/session.js'

export function AccessRequired({message}) {
  return (
    <div className="panel hero corner-red">
      <div className="big disp">Access requires a magic link</div>
      <p className="dim">
        This arena is invite-only. Ask the operator for a magic link and open it in this browser. The link signs
        you in for a few days.
      </p>
      {message && <div className="note err">{message}</div>}
    </div>
  )
}

/** #/magic?token=... — redeems the fragment token, stores the session, strips the URL. */
export function Magic({onDone}) {
  const signedIn = useSyncExternalStore(subscribeSession, () => hasSession())
  const [state, setState] = useState(() =>
    parseMagicToken(window.location.hash) ? {status: 'working'} : {status: 'none'},
  )

  useEffect(() => {
    let alive = true
    consumeMagicToken({api}).then(res => {
      if (!alive) return
      if (res.status === 'ok') onDone()
      else setState(res)
    })
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (state.status === 'working') {
    return (
      <div className="panel hero">
        <div className="big disp pulse">Checking your pass…</div>
      </div>
    )
  }
  if (signedIn) {
    // A usable session already exists (e.g. an old/duplicate link was opened in a signed-in browser):
    // don't claim access is required.
    return (
      <div className="panel hero">
        <div className="big disp">You are signed in</div>
        {state.status === 'error' && (
          <div className="note err">Magic link could not be redeemed: {state.error}. Your existing session is still active.</div>
        )}
        <p className="dim">
          <a href="#/arena" style={{color: 'var(--amber)'}}>
            Go to the arena
          </a>
        </p>
      </div>
    )
  }
  return <AccessRequired message={state.status === 'error' ? `Magic link could not be redeemed: ${state.error}` : null} />
}
