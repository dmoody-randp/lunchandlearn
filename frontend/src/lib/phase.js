// Per-fighter phase derivation for the match screen. Pure functions: everything the UI shows about
// "is it actually doing something?" comes from match.status + match.progress[side] (harness progress.json).

export const STALE_S = 30

/** Phases during which the fighter is expected to be writing progress. A finishing fighter has stopped
 *  writing on purpose (its harness is done), so a heartbeat age would only ever look stale. */
export const HEARTBEAT_PHASES = ['starting', 'running']
export const showsHeartbeat = phase => HEARTBEAT_PHASES.includes(phase)

/**
 * -> {phase, label, detail}. phase is one of queued | starting | running | finishing | judging | complete | failed.
 *  - queued: workflow not started
 *  - running + no progress.json yet (container cold start): starting
 *  - running + progress.phase 'starting': starting (detail = harness last_action, e.g. "Downloading workspace")
 *  - running + progress otherwise: running; progress.phase 'done' (this side finished, opponent still going): finishing
 */
export function fighterPhase(match, side) {
  const status = match?.status
  if (status === 'queued') return {phase: 'queued', label: 'Waiting for a ring…', detail: null}
  if (status === 'judging') return {phase: 'judging', label: 'Judge deliberating…', detail: null}
  if (status === 'complete') return {phase: 'complete', label: 'Complete', detail: null}
  if (status === 'failed') return {phase: 'failed', label: 'Failed', detail: null}
  const p = match?.progress?.[side]
  if (!p) return {phase: 'starting', label: 'Starting container… (usually up to a minute)', detail: null}
  if (p.phase === 'starting') {
    return {phase: 'starting', label: 'Starting container… (usually up to a minute)', detail: p.last_action || null}
  }
  if (p.phase === 'done') return {phase: 'finishing', label: 'Finished — waiting for the other corner', detail: null}
  return {phase: 'running', label: 'Agent running', detail: p.last_action || null}
}

/** Whole seconds since the progress heartbeat (never negative; null when there is no usable timestamp). */
export function heartbeatAgeS(progress, now) {
  const t = Date.parse(progress?.updated_at)
  if (Number.isNaN(t)) return null
  return Math.max(0, Math.round((now - t) / 1000))
}

export const isStale = ageS => ageS !== null && ageS > STALE_S

/** "last update 7s ago" (> 30 s adds an amber, non-error "still working…"). */
export function heartbeatText(ageS) {
  if (ageS === null) return ''
  const ago = ageS < 60 ? `${ageS}s` : `${Math.floor(ageS / 60)}m ${ageS % 60}s`
  return `last update ${ago} ago` + (isStale(ageS) ? ' — still working…' : '')
}

/** Elapsed since created_at as m:ss (h:mm:ss from one hour). Empty string when created_at is unusable. */
export function fmtElapsed(createdAt, now) {
  const t = Date.parse(createdAt)
  if (Number.isNaN(t)) return ''
  const s = Math.max(0, Math.floor((now - t) / 1000))
  const sec = String(s % 60).padStart(2, '0')
  if (s < 3600) return `${Math.floor(s / 60)}:${sec}`
  return `${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}:${sec}`
}
