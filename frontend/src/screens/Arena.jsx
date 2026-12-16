import React, {useEffect, useState} from 'react'
import Mech from '../components/Mech.jsx'
import {ErrorNote, Loading} from '../components/ui.jsx'
import {api} from '../lib/client.js'
import {useAsync} from '../lib/hooks.js'
import {matchHref, navigate} from '../lib/router.js'

const JUDGE_MODES = [
  ['single', 'KPIs + LLM judge (blinded, position-randomized)'],
  ['both_orders', 'KPIs + LLM judge, both orderings'],
]

function Corner({side, label, model}) {
  const color = side === 'red' ? '#ff3b30' : '#1e90ff'
  return (
    <div className={`panel fighter ${side} corner-${side}`}>
      <div className="disp dim small">{label}</div>
      <div className="fname">{model ? model.display || model.model_key : '—'}</div>
      <Mech color={color} flip={side === 'blue'} />
      {model && typeof model.elo === 'number' && (
        <div className="dim small">
          Elo {Math.round(model.elo)} &middot; {model.wins ?? 0}W-{model.losses ?? 0}L
          {model.draws ? `-${model.draws}D` : ''}
        </div>
      )}
    </div>
  )
}

export default function Arena() {
  const tasks = useAsync(() => api.tasks(), [])
  const models = useAsync(() => api.models(), [])
  const [taskId, setTaskId] = useState('')
  const [red, setRed] = useState('')
  const [blue, setBlue] = useState('')
  const [judge, setJudge] = useState('')
  const [mode, setMode] = useState('single')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  const taskList = tasks.data || []
  const modelList = models.data || []

  useEffect(() => {
    if (!taskId && taskList.length) setTaskId(taskList[0].task_id)
  }, [taskList, taskId])
  useEffect(() => {
    if (modelList.length && !red) {
      setRed(modelList[0].model_key)
      setBlue((modelList[1] || modelList[0]).model_key)
      setJudge((modelList.find(m => m.model_key === 'opus-5-5') || modelList[0]).model_key)
    }
  }, [modelList, red])

  const task = taskList.find(t => t.task_id === taskId)
  const redM = modelList.find(m => m.model_key === red)
  const blueM = modelList.find(m => m.model_key === blue)
  const same = red && red === blue

  async function fight() {
    setBusy(true)
    setError(null)
    try {
      const m = await api.createMatch({task_id: taskId, red, blue, judge_model_key: judge, judge_mode: mode})
      navigate(matchHref(m.match_id))
    } catch (e) {
      setError(e)
      setBusy(false)
    }
  }

  if (tasks.loading && !tasks.data) return <Loading what="the arena" />
  const loadErr = tasks.error || models.error

  const modelOptions = modelList.map(m => (
    <option key={m.model_key} value={m.model_key}>
      {m.display || m.model_key}
    </option>
  ))

  return (
    <div>
      <ErrorNote error={loadErr} />
      <div className="panel">
        <div className="row">
          <div className="col">
            <label htmlFor="task">Challenge (from task library)</label>
            <select id="task" value={taskId} onChange={e => setTaskId(e.target.value)}>
              {taskList.map(t => (
                <option key={t.task_id} value={t.task_id}>
                  [{t.type}] {t.name}
                </option>
              ))}
            </select>
            {task && (
              <div className="small dim" style={{marginTop: 6}}>
                Tools: {(task.tools || []).join(', ')} &middot; Check:{' '}
                <span className="mono">{task.check_command || 'rubric only'}</span> &middot; Difficulty:{' '}
                {task.difficulty} &middot; Limits: {task.limits?.max_turns} turns
                &nbsp;
                <a
                  href="#/tasks"
                  style={{color: 'var(--amber)'}}
                >
                  + add new task
                </a>
              </div>
            )}
          </div>
          <div className="col">
            <label htmlFor="red">Red corner</label>
            <select id="red" value={red} onChange={e => setRed(e.target.value)}>
              {modelOptions}
            </select>
            <label htmlFor="blue">Blue corner</label>
            <select id="blue" value={blue} onChange={e => setBlue(e.target.value)}>
              {modelOptions}
            </select>
          </div>
          <div className="col">
            <label htmlFor="judge">Judge model</label>
            <select id="judge" value={judge} onChange={e => setJudge(e.target.value)}>
              {modelOptions}
            </select>
            <label htmlFor="mode">Judging mode</label>
            <select id="mode" value={mode} onChange={e => setMode(e.target.value)}>
              {JUDGE_MODES.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
            <div style={{marginTop: 14}}>
              <button className="btn" onClick={fight} disabled={busy || !taskId || !red || !blue || same}>
                {busy ? 'Entering the ring…' : 'Fight!'}
              </button>
              {same && (
                <div className="small" style={{color: 'var(--red)', marginTop: 6}}>
                  Pick two different models.
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
      <ErrorNote error={error} />

      <div className="fighters">
        <Corner side="red" label="Red corner" model={redM} />
        <div className="vs">VS</div>
        <Corner side="blue" label="Blue corner" model={blueM} />
      </div>
      <div className="note">
        Both fighters run the same Strands agent harness with identical tools and limits. Hit FIGHT to watch the
        match live.
      </div>
    </div>
  )
}
