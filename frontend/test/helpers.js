import {act} from 'react'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

/** Retries `fn` (which should throw until its assertion holds) using real timers, inside act(). */
export async function waitFor(fn, {timeout = 5000, interval = 20} = {}) {
  const start = Date.now()
  for (;;) {
    try {
      return fn()
    } catch (e) {
      if (Date.now() - start > timeout) throw e
    }
    await act(async () => {
      await new Promise(r => setTimeout(r, interval))
    })
  }
}

export async function click(el) {
  await act(async () => {
    el.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true}))
  })
}

/** Sets a <select>/<input> value the way React expects and fires the change event. */
export async function setValue(el, value) {
  const proto = el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype
  await act(async () => {
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value)
    el.dispatchEvent(new Event(el instanceof HTMLSelectElement ? 'change' : 'input', {bubbles: true}))
  })
}

export const buttonByText = (root, re) => [...root.querySelectorAll('button')].find(b => re.test(b.textContent))

export async function gotoHash(hash) {
  await act(async () => {
    window.location.hash = hash
    window.dispatchEvent(new HashChangeEvent('hashchange'))
  })
}
