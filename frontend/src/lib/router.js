// Hash routes (SPEC §10): #/arena #/tasks #/leaderboard #/history #/match/<id> #/magic
export const TABS = [
  ['arena', 'Arena'],
  ['tasks', 'Task library'],
  ['leaderboard', 'Leaderboard'],
  ['history', 'History'],
]

export function parseRoute(hash) {
  const raw = (hash || '').replace(/^#/, '')
  const [pathPart, queryPart = ''] = raw.split('?')
  const segs = pathPart.split('/').filter(Boolean)
  const query = Object.fromEntries(new URLSearchParams(queryPart))
  const name = segs[0] || 'arena'
  if (name === 'match' && segs[1]) {
    try {
      return {name: 'match', id: decodeURIComponent(segs[1]), query}
    } catch {
      // Malformed percent-encoding (e.g. "#/match/%E0%A4%A"): fall back to the arena route.
      return {name: 'arena', query}
    }
  }
  if (['arena', 'tasks', 'leaderboard', 'history', 'magic'].includes(name)) return {name, query}
  return {name: 'arena', query}
}

export function navigate(hash) {
  window.location.hash = hash
}

export const matchHref = (id, query) => `#/match/${encodeURIComponent(id)}${query ? '?' + query : ''}`
