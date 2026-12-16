import {describe, expect, it} from 'vitest'
import {MAX_WORKSPACE_BYTES, parseWorkspaceFiles} from '../src/lib/workspace.js'

describe('parseWorkspaceFiles', () => {
  it('returns null files for empty input', () => {
    expect(parseWorkspaceFiles('')).toEqual({files: null, errors: []})
    expect(parseWorkspaceFiles('  \n ')).toEqual({files: null, errors: []})
  })

  it('splits on ### path header lines', () => {
    const {files, errors} = parseWorkspaceFiles('### src/app.py\nprint("hi")\n\n### tests/test_app.py\ndef test_x():\n    assert 1\n')
    expect(errors).toEqual([])
    expect(files).toEqual({
      'src/app.py': 'print("hi")\n',
      'tests/test_app.py': 'def test_x():\n    assert 1\n',
    })
  })

  it('handles CRLF, an empty file and a single file without trailing newline', () => {
    expect(parseWorkspaceFiles('### a.txt\r\nhello').files).toEqual({'a.txt': 'hello'})
    expect(parseWorkspaceFiles('### empty.txt\n### b.txt\nx').files).toEqual({'empty.txt': '', 'b.txt': 'x'})
  })

  it('keeps ### lines that are not headers (no space / deeper markdown) as content', () => {
    const {files} = parseWorkspaceFiles('### README.md\n####not a header\n#!shebang')
    expect(files['README.md']).toBe('####not a header\n#!shebang')
  })

  it('rejects absolute, parent-relative, backslash and duplicate paths', () => {
    expect(parseWorkspaceFiles('### /etc/passwd\nx').errors[0]).toMatch(/relative/)
    expect(parseWorkspaceFiles('### ../x\nx').errors[0]).toMatch(/invalid path/)
    expect(parseWorkspaceFiles('### a\\b\nx').errors[0]).toMatch(/forward slashes/)
    expect(parseWorkspaceFiles('### a\nx\n### a\ny').errors).toEqual(['duplicate path: a'])
    expect(parseWorkspaceFiles('### /abs\nx').files).toBeNull()
  })

  it('rejects content before the first header', () => {
    expect(parseWorkspaceFiles('oops\n### a\nx').errors).toEqual(['content found before the first "### path" header'])
  })

  it('enforces the 200 KB total limit', () => {
    const big = 'x'.repeat(MAX_WORKSPACE_BYTES + 1)
    const r = parseWorkspaceFiles(`### big.txt\n${big}`)
    expect(r.files).toBeNull()
    expect(r.errors[0]).toMatch(/max 204800/)
  })
})

describe('buildTaskPayload', () => {
  it('maps the add-task form to the POST /api/tasks body', async () => {
    const {buildTaskPayload} = await import('../src/screens/Tasks.jsx')
    const f = {name: ' N ', type: 'coding', difficulty: 'easy', prompt: 'P', tools: ['files'], check_command: ' pytest ', rubric: '',
      max_turns: '10', timeout_s: '60', max_tokens: '1000', workspace: ''}
    expect(buildTaskPayload(f, {'a.py': 'x'})).toEqual({
      name: 'N', type: 'coding', difficulty: 'easy', prompt: 'P', tools: ['files'], check_command: 'pytest',
      limits: {max_turns: 10, timeout_s: 60, max_tokens: 1000}, workspace_files: {'a.py': 'x'},
    })
    expect(buildTaskPayload(f, null)).not.toHaveProperty('workspace_files')
  })
})

describe('summarizeEvent (harness transcript shapes)', () => {
  it('summarizes each event type and tolerates missing fields', async () => {
    const {summarizeEvent: s} = await import('../src/lib/format.js')
    expect(s({type: 'model', turn: 3, text: 'hi', tool_uses: ['run_shell', {name: 'read_file'}]})).toBe('turn 3: hi → [run_shell, read_file]')
    expect(s({type: 'model', turn: 4, error: 'throttled'})).toBe('turn 4: ERROR throttled')
    expect(s({type: 'tool_call', tool: 'run_shell', id: 'x', input: {cmd: 'ls'}})).toBe('run_shell {"cmd":"ls"}')
    expect(s({type: 'tool_result', tool: 'run_shell', status: 'ok', output: 'done'})).toBe('run_shell [ok] done')
    expect(s({type: 'check', command: 'pytest -q', passed: false, output: '1 failed'})).toBe('$ pytest -q FAILED 1 failed')
    expect(s({type: 'check', command: 'pytest', passed: null, output: null})).toBe('$ pytest')
    expect(s({type: 'model'})).toBe('')
    expect(s({type: 'tool_call'})).toBe('tool')
  })
})
