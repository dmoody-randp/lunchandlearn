import {createClient} from './api.js'
import {createMockFetch} from './mock.js'

export const MOCK = import.meta.env.VITE_MOCK === '1'

// App-wide client. VITE_MOCK=1 swaps the network for the in-memory fake API;
// VITE_API_BASE overrides the relative /api base (local dev against a deployed API).
// A 401 clears the session, which the App observes via subscribeSession().
export const api = createClient({
  base: import.meta.env.VITE_API_BASE || '/api',
  fetchImpl: MOCK ? createMockFetch() : undefined,
})
