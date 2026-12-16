import {afterEach, describe, expect, it} from 'vitest'
import React, {act} from 'react'
import {createRoot} from 'react-dom/client'
import {useAsync} from '../src/lib/hooks.js'
import './helpers.js'

function deferred() {
  let resolve
  let reject
  const promise = new Promise((res, rej) => {
    resolve = res
    reject = rej
  })
  return {promise, resolve, reject}
}

describe('useAsync', () => {
  let root
  let el
  afterEach(() => {
    act(() => root.unmount())
    el.remove()
  })

  function mount(Comp) {
    el = document.createElement('div')
    document.body.appendChild(el)
    root = createRoot(el)
    return act(async () => root.render(React.createElement(Comp)))
  }

  it('latest call wins when responses arrive out of order', async () => {
    const calls = []
    let latest
    function Comp() {
      latest = useAsync(() => {
        const d = deferred()
        calls.push(d)
        return d.promise
      }, [])
      return null
    }
    await mount(Comp)
    await act(async () => {
      latest.reload()
    })
    expect(calls).toHaveLength(2)
    await act(async () => calls[1].resolve('second'))
    expect(latest.data).toBe('second')
    // the older request resolves late: it must not overwrite the newer data
    await act(async () => calls[0].resolve('first'))
    expect(latest.data).toBe('second')
    expect(latest.loading).toBe(false)
  })

  it('a stale rejection does not clobber newer data or set an error', async () => {
    const calls = []
    let latest
    function Comp() {
      latest = useAsync(() => {
        const d = deferred()
        calls.push(d)
        return d.promise
      }, [])
      return null
    }
    await mount(Comp)
    await act(async () => {
      latest.reload()
    })
    await act(async () => calls[1].resolve('fresh'))
    await act(async () => calls[0].reject(new Error('late failure')))
    expect(latest.data).toBe('fresh')
    expect(latest.error).toBeNull()
  })

  it('keeps the previous data when a reload rejects, and exposes the error', async () => {
    let n = 0
    let latest
    function Comp() {
      latest = useAsync(async () => {
        if (++n === 2) throw new Error('boom')
        return 'ok-' + n
      }, [])
      return null
    }
    await mount(Comp)
    expect(latest).toMatchObject({data: 'ok-1', error: null, loading: false})
    await act(async () => {
      await latest.reload()
    })
    expect(latest.data).toBe('ok-1')
    expect(latest.error.message).toBe('boom')
    expect(latest.loading).toBe(false)
    await act(async () => {
      await latest.reload()
    })
    expect(latest).toMatchObject({data: 'ok-3', error: null})
  })
})
