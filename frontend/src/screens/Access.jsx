import React, {useEffect, useState} from 'react'
import {api} from '../lib/client.js'
import {consumeMagicToken, parseMagicToken} from '../lib/magic.js'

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
  return <AccessRequired message={state.status === 'error' ? `Magic link could not be redeemed: ${state.error}` : null} />
}
