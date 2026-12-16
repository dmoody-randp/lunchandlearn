import React, {useMemo, useState} from 'react'
import {ErrorNote, Loading} from '../components/ui.jsx'
import {api} from '../lib/client.js'
import {useAsync} from '../lib/hooks.js'
import {parseWorkspaceFiles} from '../lib/workspace.js'

const TOOLS = ['files', 'shell', 'python']
const BLANK = {
  name: '',
  type: 'coding',
  difficulty: 'medium',
  prompt: '',
  tools: ['files', 'shell', 'python'],
  check_command: '',
  rubric: '',
  max_turns: 40,
  timeout_s: 900,
  max_tokens: 200000,
  workspace: '',
}

/** Builds the POST /api/tasks body from the form. Pure so it can be unit-tested. */
export function buildTaskPayload(f, files) {
  const body = {
    name: f.name.trim(),
    type: f.type,
    difficulty: f.difficulty,
    prompt: f.prompt.trim(),
    tools: f.tools,
    limits: {max_turns: Number(f.max_turns), timeout_s: Number(f.timeout_s), max_tokens: Number(f.max_tokens)},
  }
  if (f.check_command.trim()) body.check_command = f.check_command.trim()
  if (f.rubric.trim()) body.rubric = f.rubric.trim()
  if (files) body.workspace_files = files
  return body
}

const LIMIT_LABELS = {max_turns: 'max turns', timeout_s: 'timeout', max_tokens: 'max tokens'}

// Blank / whitespace-only / non-numeric input is invalid; Number('') === 0 must never be treated as a value.
function positiveInt(v) {
  if (typeof v === 'number') return Number.isSafeInteger(v) && v > 0
  if (typeof v !== 'string' || !v.trim()) return false
  const n = Number(v)
  return Number.isSafeInteger(n) && n > 0
}

/**
 * Pure validation of the add-task form. `workspace` is the parseWorkspaceFiles() result
 * ({files, errors}) or null. Returns {valid, errors} with human-readable messages.
 */
export function validateTaskForm(f, workspace) {
  const errors = []
  if (!String(f?.name ?? '').trim()) errors.push('Name is required')
  if (!String(f?.prompt ?? '').trim()) errors.push('Prompt is required')
  for (const k of Object.keys(LIMIT_LABELS)) {
    if (!positiveInt(f?.[k])) errors.push(`Limit "${LIMIT_LABELS[k]}" must be a positive whole number`)
  }
  if (!Array.isArray(f?.tools) || f.tools.length === 0) errors.push('Select at least one tool')
  if (workspace?.errors?.length) errors.push(...workspace.errors)
  return {valid: errors.length === 0, errors}
}

function AddForm({onAdded}) {
  const [f, setF] = useState(BLANK)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [done, setDone] = useState(null)
  const ws = useMemo(() => parseWorkspaceFiles(f.workspace), [f.workspace])
  const set = k => e => setF({...f, [k]: e.target.value})
  const toggleTool = t => setF({...f, tools: f.tools.includes(t) ? f.tools.filter(x => x !== t) : [...f.tools, t]})
  const {valid} = validateTaskForm(f, ws)

  async function submit(e) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    setDone(null)
    try {
      const t = await api.createTask(buildTaskPayload(f, ws.files))
      setDone(t)
      setF(BLANK)
      onAdded()
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="panel corner-red" onSubmit={submit}>
      <h2>Add a challenge</h2>
      <label htmlFor="tname">Name</label>
      <input id="tname" value={f.name} onChange={set('name')} placeholder="e.g. Add retry logic to the S3 uploader" />
      <div className="row">
        <div className="col" style={{minWidth: 120}}>
          <label htmlFor="ttype">Type</label>
          <select id="ttype" value={f.type} onChange={set('type')}>
            <option value="coding">coding</option>
            <option value="agentic">agentic</option>
          </select>
        </div>
        <div className="col" style={{minWidth: 120}}>
          <label htmlFor="tdiff">Difficulty</label>
          <select id="tdiff" value={f.difficulty} onChange={set('difficulty')}>
            <option>easy</option>
            <option>medium</option>
            <option>hard</option>
          </select>
        </div>
      </div>
      <label htmlFor="tprompt">Prompt given to both models</label>
      <textarea id="tprompt" value={f.prompt} onChange={set('prompt')} />
      <label>Tools</label>
      <div className="checks">
        {TOOLS.map(t => (
          <label key={t}>
            <input type="checkbox" checked={f.tools.includes(t)} onChange={() => toggleTool(t)} /> {t}
          </label>
        ))}
      </div>
      <label htmlFor="tcheck">Check command (optional)</label>
      <input id="tcheck" value={f.check_command} onChange={set('check_command')} placeholder="pytest -q" />
      <label htmlFor="trubric">Judge rubric (optional)</label>
      <textarea id="trubric" value={f.rubric} onChange={set('rubric')} />
      <label>Limits</label>
      <div className="grid3">
        <input aria-label="max turns" type="number" min="1" value={f.max_turns} onChange={set('max_turns')} />
        <input aria-label="timeout seconds" type="number" min="1" value={f.timeout_s} onChange={set('timeout_s')} />
        <input aria-label="max tokens" type="number" min="1" value={f.max_tokens} onChange={set('max_tokens')} />
      </div>
      <div className="small dim">max turns &middot; timeout (s) &middot; max tokens</div>
      <label htmlFor="tws">Workspace files (optional, ≤ 200 KB)</label>
      <textarea
        id="tws"
        className="mono"
        style={{minHeight: 120}}
        value={f.workspace}
        onChange={set('workspace')}
        placeholder={'### src/app.py\nprint("hello")\n### tests/test_app.py\ndef test_ok():\n    assert True'}
      />
      <div className="small dim">
        Start each file with a <span className="mono">### path/to/file</span> line.
        {ws.files && ` ${Object.keys(ws.files).length} file(s) parsed.`}
      </div>
      {ws.errors.map(m => (
        <div key={m} className="note err">
          {m}
        </div>
      ))}
      <ErrorNote error={error} />
      {done && <div className="note ok">Added “{done.name}” ({done.task_id}).</div>}
      <div style={{marginTop: 14}}>
        <button className="btn sm" type="submit" disabled={busy || !valid}>
          {busy ? 'Adding…' : 'Add to library'}
        </button>
      </div>
    </form>
  )
}

export default function Tasks() {
  const tasks = useAsync(() => api.tasks(), [])
  return (
    <div className="row">
      <div className="col" style={{flex: 2}}>
        <div className="panel">
          <h2 style={{marginBottom: 10}}>Task library</h2>
          <ErrorNote error={tasks.error} />
          {tasks.loading && !tasks.data ? (
            <Loading what="tasks" />
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Challenge</th>
                  <th>Type</th>
                  <th>Tools</th>
                  <th>Check</th>
                  <th>Diff.</th>
                  <th>Limits</th>
                </tr>
              </thead>
              <tbody>
                {(tasks.data || []).map(t => (
                  <tr key={t.task_id}>
                    <td>
                      <b>{t.name}</b>
                      <div className="small dim">{t.created_by === 'user' ? 'user-added' : t.created_by}</div>
                    </td>
                    <td>
                      <span className={'tag ' + (t.type === 'coding' ? 'b' : 'g')}>{t.type}</span>
                    </td>
                    <td className="dim small">{(t.tools || []).join(', ')}</td>
                    <td className="mono small">{t.check_command || 'rubric only'}</td>
                    <td>{t.difficulty}</td>
                    <td className="small dim">
                      {t.limits?.max_turns}t / {t.limits?.timeout_s}s
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div className="note">Every task runs with the same harness, tools and limits for both fighters.</div>
        </div>
      </div>
      <div className="col">
        <AddForm onAdded={tasks.reload} />
      </div>
    </div>
  )
}
