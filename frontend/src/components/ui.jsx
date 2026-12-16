import React from 'react'

export function Bar({label, val, max, cls, fmt}) {
  const pct = max > 0 ? Math.min(100, Math.max(0, (val / max) * 100)) : 0
  return (
    <div className={cls}>
      <div className="barlbl">
        <span>{label}</span>
        <span>{fmt ? fmt(val) : val}</span>
      </div>
      <div className={'bar ' + (cls || '')}>
        <i style={{width: pct + '%'}} />
      </div>
    </div>
  )
}

const STATUS_CLASS = {queued: '', running: 'b', judging: 'm', complete: 'g', failed: 'r'}

export function StatusTag({status}) {
  return <span className={'tag ' + (STATUS_CLASS[status] ?? '')}>{status || '?'}</span>
}

export function ErrorNote({error, children}) {
  if (!error && !children) return null
  return <div className="note err">{children || error.message || String(error)}</div>
}

export function Loading({what = 'data'}) {
  return <div className="dim small pulse">Loading {what}…</div>
}

// Red / blue score row used by the verdict banner (bars grow towards the centre label).
export function ScoreRow({label, red, blue, bars = true}) {
  const w = v => Math.min(100, Math.max(0, v ?? 0)) + '%'
  return (
    <div className="score">
      <div className="l">
        <b>{red ?? '—'}</b>
        {bars && (
          <div className="sbar">
            <i style={{width: w(red)}} />
          </div>
        )}
      </div>
      <div className="m">{label}</div>
      <div className="r">
        <b>{blue ?? '—'}</b>
        {bars && (
          <div className="sbar">
            <i style={{width: w(blue)}} />
          </div>
        )}
      </div>
    </div>
  )
}
