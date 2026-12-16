import React from 'react'
import {ErrorNote, Loading} from '../components/ui.jsx'
import {api} from '../lib/client.js'
import {fmtNum, modelName} from '../lib/format.js'
import {useAsync} from '../lib/hooks.js'

export default function Leaderboard() {
  const board = useAsync(() => api.leaderboard(), [])
  const models = useAsync(() => api.models(), [])
  const rows = [...(board.data || [])].sort((a, b) => b.elo - a.elo)
  const lo = Math.min(1400, ...rows.map(r => r.elo))
  const hi = Math.max(1600, ...rows.map(r => r.elo))
  return (
    <div className="panel">
      <h2 style={{marginBottom: 10}}>
        Leaderboard <span className="dim small">&middot; Elo, K=32</span>
      </h2>
      <ErrorNote error={board.error} />
      {board.loading && !board.data ? (
        <Loading what="ratings" />
      ) : (
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>Model</th>
              <th>Elo</th>
              <th />
              <th>W-L-D</th>
              <th>Matches</th>
              <th>Win %</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => {
              const winPct = typeof r.win_pct === 'number' ? r.win_pct : r.matches ? (r.wins / r.matches) * 100 : 0
              return (
                <tr key={r.model_key}>
                  <td className="rank">{i + 1}</td>
                  <td>
                    <b>{r.display || modelName(models.data, r.model_key)}</b>
                  </td>
                  <td className="mono">{Math.round(r.elo)}</td>
                  <td style={{width: 240}}>
                    <span className="eloBar" style={{width: ((r.elo - lo) / (hi - lo)) * 200 + 6}} />
                  </td>
                  <td>
                    {r.wins ?? 0}-{r.losses ?? 0}-{r.draws ?? 0}
                  </td>
                  <td>{r.matches ?? 0}</td>
                  <td>{fmtNum(winPct, 0)}%</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
      <div className="note">Ratings start at 1500 and update after every completed match.</div>
    </div>
  )
}
