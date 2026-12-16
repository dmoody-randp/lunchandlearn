import {useCallback, useEffect, useRef, useState} from 'react'

/** Loads data on mount / when deps change. Returns {data, error, loading, reload}. */
export function useAsync(fn, deps = []) {
  const [state, setState] = useState({data: null, error: null, loading: true})
  const alive = useRef(true)
  const seq = useRef(0)
  const run = useCallback(() => {
    const mine = ++seq.current
    const current = () => alive.current && seq.current === mine // only the latest request may write state
    setState(s => ({...s, loading: true}))
    return fn().then(
      data => current() && setState({data, error: null, loading: false}),
      error => current() && setState(s => ({data: s.data, error, loading: false})),
    )
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  useEffect(() => {
    alive.current = true
    run()
    return () => {
      alive.current = false
    }
  }, [run])
  return {...state, reload: run}
}

/** Current time (ms), re-read every `ms` while `active`; used for elapsed timers and heartbeat ages. */
export function useNow(active = true, ms = 1000) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return undefined
    setNow(Date.now())
    const t = setInterval(() => setNow(Date.now()), ms)
    return () => clearInterval(t)
  }, [active, ms])
  return now
}
