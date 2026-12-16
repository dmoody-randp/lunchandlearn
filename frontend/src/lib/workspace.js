// Parses the "workspace files" textarea into the {path: content} object used by
// POST /api/tasks `workspace_files`. Format:
//
//   ### src/app.py
//   print("hi")
//   ### tests/test_app.py
//   def test_x(): ...
//
// Each `### <path>` line starts a file; everything up to the next header is its content.
export const MAX_WORKSPACE_BYTES = 200 * 1024

const HEADER = /^###[ \t]+(.+?)[ \t]*$/

function byteLength(s) {
  return new TextEncoder().encode(s).length
}

// File names that would collide with Object.prototype members on a plain {} (files['__proto__'] = ...
// silently drops the file), so they are refused outright.
const RESERVED_NAMES = new Set(['__proto__', 'constructor', 'prototype'])

// Advisory only: the server/harness canonicalizes and confines paths again.
function pathError(p) {
  if (p.startsWith('/') || /^[A-Za-z]:[\\/]/.test(p)) return `path must be relative: ${p}`
  if (p.includes('\\')) return `use forward slashes in path: ${p}`
  if (p.includes('\0')) return 'path must not contain NUL bytes'
  const segs = p.split('/')
  if (segs.some(seg => seg === '..' || seg === '.' || seg === '')) return `invalid path: ${p}`
  if (RESERVED_NAMES.has(p)) return `reserved file name: ${p}`
  return null
}

export function parseWorkspaceFiles(text) {
  const files = {}
  const errors = []
  if (!text || !text.trim()) return {files: null, errors}

  let current = null // path of the file being collected; null = skipping (before 1st header / bad header)
  let buf = []
  const flush = () => {
    // Lines were split on "\n", so joining keeps the newline that ends each content line.
    if (current !== null) files[current] = buf.join('\n')
    buf = []
  }

  for (const line of text.replace(/\r\n?/g, '\n').split('\n')) {
    const m = HEADER.exec(line)
    if (m) {
      flush()
      const p = m[1].trim()
      const err = pathError(p) || (Object.prototype.hasOwnProperty.call(files, p) ? `duplicate path: ${p}` : null)
      if (err) errors.push(err)
      current = err ? null : p
    } else if (current !== null) {
      buf.push(line)
    } else if (line.trim() && !errors.length) {
      errors.push('content found before the first "### path" header')
    }
  }
  flush()

  const total = Object.entries(files).reduce((n, [p, c]) => n + byteLength(p) + byteLength(c), 0)
  if (total > MAX_WORKSPACE_BYTES) errors.push(`workspace files total ${total} bytes (max ${MAX_WORKSPACE_BYTES})`)
  const uniq = [...new Set(errors)]
  if (!uniq.length && Object.keys(files).length === 0) return {files: null, errors: []}
  return {files: uniq.length ? null : files, errors: uniq}
}
