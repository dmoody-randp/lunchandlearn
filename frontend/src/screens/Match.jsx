import React, {useEffect, useRef, useState} from 'react'
import Mech from '../components/Mech.jsx'
import {Bar, ErrorNote, Loading, ScoreRow, StatusTag} from '../components/ui.jsx'
import {api} from '../lib/client.js'
import {fmtCost, fmtDelta, fmtTokens, modelName, summarizeEvent} from '../lib/format.js'
import {useAsync, useNow} from '../lib/hooks.js'
import {fighterPhase, fmtElapsed, heartbeatAgeS, heartbeatText, isStale, showsHeartbeat} from '../lib/phase.js'

const POLL_MS = 2000
const TERMINAL = ['complete', 'failed']
const SIDES = ['red', 'blue']
const COLORS = {red: '#ff3b30', blue: '#1e90ff'}

function kpiView(match, side) {
  const k = match?.results?.[side]?.kpis
  const p = match?.progress?.[side]
  return {
    turns: k?.turns ?? p?.turns ?? 0,
    tools: k?.tool_calls ?? p?.tool_calls ?? 0,
    tokens: k ? (k.input_tokens || 0) + (k.output_tokens || 0) : p?.tokens ?? 0,
    cost: k?.cost_usd,
    lastAction: p?.last_action,
  }
}

function PhaseIndicator({match, side, now}) {
  const {phase, label, detail} = fighterPhase(match, side)
  if (phase === 'complete' || phase === 'failed') return null
  const p = match?.progress?.[side]
  const live = showsHeartbeat(phase) // starting | running; a finishing fighter shows neither pulse nor heartbeat
  const age = live ? heartbeatAgeS(p, now) : null
  const stale = isStale(age)
  return (
    <div className={`phase phase-${phase}`} data-testid={`phase-${side}`} data-phase={phase}>
      <div className="phase-label">
        <span className={'dot' + (live ? ' pulse' : '')} data-testid={`pulse-${side}`} />
        <b className="disp">{label}</b>
      </div>
      {detail && (
        <div className="last-action mono" data-testid={`last-action-${side}`}>
          {detail}
        </div>
      )}
      {age !== null && (
        <div className={'heartbeat small' + (stale ? ' stale' : ' dim')} data-testid={`heartbeat-${side}`} data-stale={stale}>
          {heartbeatText(age)}
        </div>
      )}
    </div>
  )
}

function Fighter({side, name, match, maxTurns, hit, ko, now}) {
  const v = kpiView(match, side)
  const label = side === 'red' ? 'Red corner' : 'Blue corner'
  const res = match?.results?.[side]
  return (
    <div className={`panel fighter ${side} corner-${side}`}>
      <div className="disp dim small">{label}</div>
      <div className="fname">{name}</div>
      <Mech color={COLORS[side]} flip={side === 'blue'} hit={hit} ko={ko} />
      <Bar label="Turns used" val={v.turns} max={maxTurns} cls={side} fmt={x => `${x} / ${maxTurns}`} />
      <div className="stats">
        <div className="stat">
          <b>{v.turns}</b>
          <span>Turns</span>
        </div>
        <div className="stat">
          <b>{v.tools}</b>
          <span>Tool calls</span>
        </div>
        <div className="stat">
          <b>{fmtTokens(v.tokens)}</b>
          <span>Tokens</span>
        </div>
        <div className="stat">
          <b>{fmtCost(v.cost)}</b>
          <span>Cost</span>
        </div>
      </div>
      <PhaseIndicator match={match} side={side} now={now} />
      {res?.kpis && (
        <div className="small dim" style={{marginTop: 6}}>
          Check:{' '}
          {res.kpis.check_passed === true ? (
            <span style={{color: 'var(--green)'}}>passed</span>
          ) : res.kpis.check_passed === false ? (
            <span style={{color: 'var(--red)'}}>failed</span>
          ) : (
            'n/a (rubric only)'
          )}{' '}
          &middot; {res.kpis.files_changed ?? 0} file(s) changed &middot; {res.kpis.tool_errors ?? 0} tool errors
        </div>
      )}
      {res && res.status && res.status !== 'finished' && (
        <div className="small" style={{color: 'var(--red)', marginTop: 6}}>
          Ended: {res.status}
          {res.error ? ` — ${res.error}` : ''}
        </div>
      )}
    </div>
  )
}

export function VerdictBanner({match, nameOf}) {
  const v = match.verdict
  const winner = v.winner
  const wName = winner === 'draw' ? 'Draw' : nameOf(winner)
  const cls = winner === 'red' ? 'winner-red' : winner === 'blue' ? 'winner-blue' : ''
  const blind = v.blinding || {}
  const delta = match.elo_delta
  return (
    <div className="banner">
      <div className="dim disp">{winner === 'draw' ? 'No winner' : 'And the winner is'}</div>
      <div className={'big disp ' + cls}>{wName}</div>
      <div style={{maxWidth: 620, margin: '14px auto 0', textAlign: 'left'}}>
        <ScoreRow label="Hard KPIs" red={v.kpi_score?.red} blue={v.kpi_score?.blue} />
        <ScoreRow label="LLM rubric" red={v.rubric_score?.red} blue={v.rubric_score?.blue} />
        <ScoreRow label="Total" red={v.total?.red} blue={v.total?.blue} />
      </div>
      {delta && (
        <div style={{marginTop: 10}}>
          {SIDES.map(s => (
            <span key={s} className={'elo-delta ' + (delta[s] >= 0 ? 'pos' : 'neg')}>
              {nameOf(s)} {fmtDelta(delta[s])} Elo
            </span>
          ))}
        </div>
      )}
      <div className="small dim" style={{marginTop: 12}}>
        Judge: {nameOf(null, v.judge_model_key)} &middot; mode: {v.mode}
        {Object.keys(blind).length > 0 && (
          <>
            {' '}
            &middot; blinding:{' '}
            {Object.entries(blind).map(([k, side], i) => (
              <span key={k}>
                {i > 0 && ', '}
                Contestant {k} = <span style={{color: `var(--${side})`}}>{side}</span> ({nameOf(side)})
              </span>
            ))}
          </>
        )}
      </div>
      {v.rationale && <p className="rationale">{v.rationale}</p>}
    </div>
  )
}

function Feed({events, filter, setFilter, nameOf}) {
  const ref = useRef(null)
  const lines = SIDES.filter(s => filter === 'all' || filter === s)
    .flatMap(side => (events[side] || []).map((ev, i) => ({side, ev, i})))
    .sort((a, b) => String(a.ev.t).localeCompare(String(b.ev.t)) || a.i - b.i)
  useEffect(() => {
    if (ref.current) ref.current.scrollTop = ref.current.scrollHeight
  }, [lines.length])
  return (
    <div className="panel">
      <h3 style={{marginBottom: 8}}>
        Fight feed <span className="dim small">(transcript events, latest 500 per fighter)</span>
      </h3>
      <div className="tabs">
        {['all', 'red', 'blue'].map(f => (
          <button key={f} className={filter === f ? 'on' : ''} onClick={() => setFilter(f)}>
            {f}
          </button>
        ))}
      </div>
      <div className="feed mono" ref={ref}>
        {lines.length === 0 && <span className="dim">No transcript events yet.</span>}
        {lines.map(({side, ev, i}) => (
          <div key={side + i} className={side === 'red' ? 'a' : 'b'}>
            <span className="t">{String(ev.t || '').slice(11, 19)} </span>[{nameOf(side)}] {ev.type}:{' '}
            {summarizeEvent(ev)}
          </div>
        ))}
      </div>
    </div>
  )
}

export default function Match({id, initialFilter}) {
  const [match, setMatch] = useState(null)
  const [error, setError] = useState(null)
  const [events, setEvents] = useState({red: [], blue: []})
  const [filter, setFilter] = useState(['red', 'blue'].includes(initialFilter) ? initialFilter : 'all')
  useEffect(() => {
    setFilter(['red', 'blue'].includes(initialFilter) ? initialFilter : 'all')
  }, [initialFilter])
  const [hit, setHit] = useState({red: false, blue: false})
  const lastTurns = useRef({red: 0, blue: 0})
  const live = !!match && !TERMINAL.includes(match.status)
  const now = useNow(live)
  const models = useAsync(() => api.models(), [])
  const task = useAsync(() => (match?.task_id ? api.task(match.task_id) : Promise.resolve(null)), [match?.task_id])

  // Poll GET /api/matches/{id} every 2 s until the match reaches a terminal status.
  useEffect(() => {
    let stopped = false
    let timer
    setMatch(null)
    setEvents({red: [], blue: []})
    lastTurns.current = {red: 0, blue: 0}

    async function tick() {
      let terminal = false
      try {
        const m = await api.match(id)
        if (stopped) return
        setMatch(m)
        setError(null)
        terminal = TERMINAL.includes(m.status)
        for (const side of SIDES) {
          const t = m.progress?.[side]?.turns ?? m.results?.[side]?.kpis?.turns ?? 0
          if (t > lastTurns.current[side]) {
            setHit(h => ({...h, [side]: true}))
            setTimeout(() => !stopped && setHit(h => ({...h, [side]: false})), 400)
          }
          lastTurns.current[side] = t
        }
        if (m.status !== 'queued') {
          const [red, blue] = await Promise.all(SIDES.map(s => api.transcript(id, s).catch(() => null)))
          if (stopped) return
          setEvents(prev => ({red: red ?? prev.red, blue: blue ?? prev.blue}))
        }
      } catch (e) {
        if (stopped) return
        setError(e)
        terminal = e.status === 404
      }
      if (!stopped && !terminal) timer = setTimeout(tick, POLL_MS)
    }
    tick()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [id])

  const nameOf = (side, key) => modelName(models.data, key || match?.[side]?.model_key)
  const maxTurns = task.data?.limits?.max_turns || 40

  if (!match) {
    return error ? <ErrorNote error={error} /> : <Loading what={`match ${id}`} />
  }
  const complete = match.status === 'complete' && match.verdict
  const winner = complete ? match.verdict.winner : null
  // Whole-match timer: ticks while live, freezes at completed_at once terminal. A terminal match without a
  // usable completed_at has no honest duration, so the timer is hidden rather than showing a made-up value.
  const completedMs = Date.parse(match.completed_at)
  const elapsed = live ? fmtElapsed(match.created_at, now) : Number.isNaN(completedMs) ? '' : fmtElapsed(match.created_at, completedMs)

  return (
    <div>
      <div className="panel">
        <div className="row" style={{alignItems: 'center'}}>
          <div className="col">
            <h2>{match.task_name}</h2>
            <div className="small dim mono">{match.match_id}</div>
          </div>
          <div className="col small dim">
            Judge: {nameOf(null, match.judge?.model_key)} ({match.judge?.mode})
          </div>
          <div className="elapsed mono small" data-testid="elapsed" title="Time since the match was created">
            {elapsed && <>&#9201; {elapsed}</>}
          </div>
          <div>
            <StatusTag status={match.status} />
          </div>
        </div>
        {live && (
          <div className="indet" data-testid="indeterminate-bar" role="progressbar" aria-label="Match in progress">
            <i />
          </div>
        )}
      </div>
      <ErrorNote error={error} />

      <div className="fighters">
        <Fighter side="red" name={nameOf('red')} match={match} maxTurns={maxTurns} hit={hit.red} ko={winner === 'blue'} now={now} />
        <div className="vs">VS</div>
        <Fighter side="blue" name={nameOf('blue')} match={match} maxTurns={maxTurns} hit={hit.blue} ko={winner === 'red'} now={now} />
      </div>

      {match.status === 'queued' && (
        <div className="banner">
          <div className="big pulse disp">Fighters entering the ring…</div>
        </div>
      )}
      {match.status === 'judging' && (
        <div className="banner">
          <div className="big pulse disp">Judges deliberating…</div>
          <div className="dim">Outputs anonymized and order-randomized before scoring</div>
        </div>
      )}
      {match.status === 'failed' && (
        <div className="banner">
          <div className="big disp winner-red">Match failed</div>
          <div className="dim">{match.error || 'The match workflow reported an error.'}</div>
        </div>
      )}
      {complete && <VerdictBanner match={match} nameOf={nameOf} />}

      <Feed events={events} filter={filter} setFilter={setFilter} nameOf={nameOf} />
    </div>
  )
}
