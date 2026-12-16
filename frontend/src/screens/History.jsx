import React from 'react'
import {ErrorNote, Loading, StatusTag} from '../components/ui.jsx'
import {api} from '../lib/client.js'
import {fmtNum, modelName, timeAgo} from '../lib/format.js'
import {useAsync} from '../lib/hooks.js'
import {matchHref, navigate} from '../lib/router.js'

export default function History() {
  const matches = useAsync(() => api.matches(), [])
  const models = useAsync(() => api.models(), [])
  const name = key => modelName(models.data, key)
  return (
    <div className="panel">
      <h2 style={{marginBottom: 10}}>
        Match history{' '}
        <button className="btn sm ghost" onClick={matches.reload}>
          Refresh
        </button>
      </h2>
      <ErrorNote error={matches.error} />
      {matches.loading && !matches.data ? (
        <Loading what="matches" />
      ) : (
        <table>
          <thead>
            <tr>
              <th>Match</th>
              <th>Challenge</th>
              <th>Red</th>
              <th>Blue</th>
              <th>Status</th>
              <th>Winner</th>
              <th>Total (R-B)</th>
              <th>When</th>
              <th>Transcript</th>
            </tr>
          </thead>
          <tbody>
            {(matches.data || []).map(m => {
              const w = m.verdict?.winner
              const total = m.verdict?.total
              return (
                <tr key={m.match_id} className="click" onClick={() => navigate(matchHref(m.match_id))}>
                  <td className="mono">
                    <a href={matchHref(m.match_id)} onClick={e => e.stopPropagation()}>
                      {m.match_id}
                    </a>
                  </td>
                  <td>{m.task_name}</td>
                  <td style={{color: 'var(--red)'}}>{name(m.red?.model_key)}</td>
                  <td style={{color: 'var(--blue)'}}>{name(m.blue?.model_key)}</td>
                  <td>
                    <StatusTag status={m.status} />
                  </td>
                  <td>
                    {w ? (
                      <span className={'tag ' + (w === 'red' ? 'r' : w === 'blue' ? 'b' : '')}>
                        {w === 'draw' ? 'draw' : name(m[w]?.model_key)}
                      </span>
                    ) : (
                      <span className="dim">—</span>
                    )}
                  </td>
                  <td className="mono">{total ? `${fmtNum(total.red)} - ${fmtNum(total.blue)}` : '—'}</td>
                  <td className="dim">{timeAgo(m.created_at)}</td>
                  <td onClick={e => e.stopPropagation()}>
                    {['red', 'blue'].map(side => (
                      <button
                        key={side}
                        className="btn sm ghost"
                        style={{marginRight: 4}}
                        onClick={() => navigate(matchHref(m.match_id, `transcript=${side}`))}
                      >
                        {side}
                      </button>
                    ))}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
      <div className="note">Latest 50 matches. Click a row to open the match view; transcript buttons jump to that fighter’s feed.</div>
    </div>
  )
}
