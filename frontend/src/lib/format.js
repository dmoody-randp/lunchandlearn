export const fmtTokens = n => (n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n ?? 0))
export const fmtCost = n => (typeof n === 'number' ? '$' + n.toFixed(n < 1 ? 3 : 2) : '—')
export const fmtNum = (n, d = 1) => (typeof n === 'number' ? (Number.isInteger(n) ? String(n) : n.toFixed(d)) : '—')
export const fmtDelta = n => (typeof n === 'number' ? (n >= 0 ? '+' : '') + n.toFixed(1) : '—')

export function timeAgo(iso, now = Date.now()) {
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return ''
  const s = Math.max(0, Math.round((now - t) / 1000))
  if (s < 60) return `${s}s ago`
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

export function modelName(models, key) {
  const m = (models || []).find(x => x.model_key === key)
  return (m && (m.display || m.name)) || key || '?'
}

// One-line summary of a transcript event (harness shapes; every field may be missing):
//   model:       {t, type, turn, text, tool_uses, error}
//   tool_call:   {t, type, tool, id, input}
//   tool_result: {t, type, tool, id, status, output}
//   check:       {t, type, command, passed, output}
export function summarizeEvent(ev, max = 220) {
  const clip = (v, n = max) => {
    if (v === undefined || v === null) return ''
    const s = typeof v === 'string' ? v : JSON.stringify(v)
    return s.length > n ? s.slice(0, n) + '…' : s
  }
  const join = (...parts) => parts.filter(p => p !== '' && p !== undefined && p !== null).join(' ')
  const toolName = u => (typeof u === 'string' ? u : u?.name || u?.tool || '')
  switch (ev.type) {
    case 'model': {
      const uses = Array.isArray(ev.tool_uses) ? ev.tool_uses.map(toolName).filter(Boolean) : []
      return join(
        ev.turn !== undefined ? `turn ${ev.turn}:` : '',
        ev.error ? `ERROR ${clip(ev.error)}` : clip(ev.text),
        uses.length ? `→ [${uses.join(', ')}]` : '',
      )
    }
    case 'tool_call':
      return join(ev.tool || 'tool', clip(ev.input, 160))
    case 'tool_result':
      return join(ev.tool, ev.status ? `[${ev.status}]` : '', clip(ev.output))
    case 'check':
      return join(
        ev.command ? `$ ${ev.command}` : '',
        ev.passed === true ? 'PASSED' : ev.passed === false ? 'FAILED' : '',
        clip(ev.output, 160),
      )
    default:
      return clip(ev.text ?? ev.content ?? ev.message ?? '')
  }
}
