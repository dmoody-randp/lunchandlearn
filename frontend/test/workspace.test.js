import {beforeAll, describe, expect, it} from 'vitest'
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

describe('parseWorkspaceFiles: size limit (bytes, not characters)', () => {
  // total = bytes(path) + bytes(content); path "a.txt" is 5 bytes
  const room = MAX_WORKSPACE_BYTES - 5

  it('accepts exactly MAX bytes and rejects MAX + 1', () => {
    const ok = parseWorkspaceFiles(`### a.txt\n${'x'.repeat(room)}`)
    expect(ok.errors).toEqual([])
    expect(Object.keys(ok.files)).toEqual(['a.txt'])
    const over = parseWorkspaceFiles(`### a.txt\n${'x'.repeat(room + 1)}`)
    expect(over.files).toBeNull()
    expect(over.errors[0]).toMatch(/max 204800/)
  })

  it('counts multibyte characters by their UTF-8 size', () => {
    // '€' is 3 bytes: room is divisible by 3, so this is exactly MAX bytes but only room/3 characters
    expect(room % 3).toBe(0)
    expect(parseWorkspaceFiles(`### a.txt\n${'€'.repeat(room / 3)}`).errors).toEqual([])
    const over = parseWorkspaceFiles(`### a.txt\n${'€'.repeat(room / 3 + 1)}`)
    expect(over.files).toBeNull()
    expect(over.errors[0]).toMatch(/max 204800/)
  })
})

describe('parseWorkspaceFiles: path validation', () => {
  it('rejects "." and empty segments', () => {
    expect(parseWorkspaceFiles('### a/./b\nx').errors).toEqual(['invalid path: a/./b'])
    expect(parseWorkspaceFiles('### a//b\nx').errors).toEqual(['invalid path: a//b'])
    expect(parseWorkspaceFiles('### ./a\nx').errors).toEqual(['invalid path: ./a'])
    expect(parseWorkspaceFiles('### a/\nx').errors).toEqual(['invalid path: a/'])
  })

  it('rejects NUL bytes', () => {
    const r = parseWorkspaceFiles('### a\u0000b\nx')
    expect(r.files).toBeNull()
    expect(r.errors[0]).toMatch(/NUL/)
  })

  it('rejects Windows drive paths', () => {
    const r = parseWorkspaceFiles('### C:\\x\nx')
    expect(r.files).toBeNull()
    expect(r.errors[0]).toMatch(/relative/)
  })

  it('rejects names that would be lost on a plain object (__proto__, constructor, prototype)', () => {
    for (const name of ['__proto__', 'constructor', 'prototype']) {
      const r = parseWorkspaceFiles(`### ${name}\nx`)
      expect(r.files).toBeNull()
      expect(r.errors).toEqual([`reserved file name: ${name}`])
    }
    // nested names are ordinary keys and stay valid
    expect(parseWorkspaceFiles('### src/constructor\nx').files).toEqual({'src/constructor': 'x'})
  })

  it('a bare ### (no path) is content, not a header', () => {
    expect(parseWorkspaceFiles('###').errors).toEqual(['content found before the first "### path" header'])
    expect(parseWorkspaceFiles('### a\n###').files).toEqual({a: '###'})
    expect(parseWorkspaceFiles('### a\n### \nx').files).toEqual({a: '### \nx'})
  })
})

describe('validateTaskForm', () => {
  const good = {name: 'N', prompt: 'P', tools: ['files'], max_turns: '40', timeout_s: '900', max_tokens: '200000'}
  let validateTaskForm
  beforeAll(async () => {
    ;({validateTaskForm} = await import('../src/screens/Tasks.jsx'))
  })

  it('accepts a complete form (strings from inputs or numbers)', () => {
    expect(validateTaskForm(good, {files: null, errors: []})).toEqual({valid: true, errors: []})
    expect(validateTaskForm({...good, max_turns: 3}, null).valid).toBe(true)
  })

  it('requires name and prompt (whitespace does not count)', () => {
    expect(validateTaskForm({...good, name: '  '}, null).errors).toEqual(['Name is required'])
    expect(validateTaskForm({...good, prompt: ''}, null).errors).toEqual(['Prompt is required'])
  })

  it('requires at least one tool', () => {
    expect(validateTaskForm({...good, tools: []}, null)).toMatchObject({valid: false, errors: ['Select at least one tool']})
  })

  it.each([
    ['empty string (Number("") is 0 but must not be treated as a value)', ''],
    ['whitespace', '   '],
    ['zero', '0'],
    ['zero number', 0],
    ['negative', '-1'],
    ['fraction', '1.5'],
    ['text', 'abc'],
    ['null', null],
    ['undefined', undefined],
    ['NaN', NaN],
    ['Infinity', 'Infinity'],
  ])('rejects a limit that is %s', (_label, v) => {
    for (const k of ['max_turns', 'timeout_s', 'max_tokens']) {
      const r = validateTaskForm({...good, [k]: v}, null)
      expect(r.valid).toBe(false)
      expect(r.errors).toHaveLength(1)
      expect(r.errors[0]).toMatch(/positive whole number/)
    }
  })

  it('includes workspace parse errors and reports every problem at once', () => {
    expect(validateTaskForm(good, {files: null, errors: ['bad path']})).toEqual({valid: false, errors: ['bad path']})
    const r = validateTaskForm({name: '', prompt: '', tools: [], max_turns: '', timeout_s: '', max_tokens: ''}, null)
    expect(r.errors).toHaveLength(6)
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
