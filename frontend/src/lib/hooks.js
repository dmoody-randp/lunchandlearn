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
