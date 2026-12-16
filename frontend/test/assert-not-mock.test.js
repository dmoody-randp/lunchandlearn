import {afterEach, beforeEach, describe, expect, it} from 'vitest'
import {execFileSync, spawnSync} from 'node:child_process'
import {mkdirSync, mkdtempSync, rmSync, writeFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join, resolve} from 'node:path'
import {MOCK_MARKER, mockBuildProblems} from '../scripts/assert-not-mock.mjs'

const script = resolve(process.cwd(), 'scripts/assert-not-mock.mjs') // vitest runs from frontend/

describe('assert-not-mock (deploy guard)', () => {
  let dist
  beforeEach(() => {
    dist = mkdtempSync(join(tmpdir(), 'dist-'))
    mkdirSync(join(dist, 'assets'))
    writeFileSync(join(dist, 'index.html'), '<html></html>')
    writeFileSync(join(dist, 'assets', 'index-abc.js'), 'console.log("real app")')
  })
  afterEach(() => rmSync(dist, {recursive: true, force: true}))

  it('accepts a normal build', () => {
    expect(mockBuildProblems(dist)).toEqual([])
    expect(execFileSync('node', [script, dist]).toString()).toContain('is not a mock build')
  })

  it('refuses a dist with the .mock-build marker', () => {
    writeFileSync(join(dist, MOCK_MARKER), 'x')
    expect(mockBuildProblems(dist)[0]).toMatch(/marker file/)
    const r = spawnSync('node', [script, dist])
    expect(r.status).toBe(1)
    expect(r.stderr.toString()).toContain('REFUSING')
  })

  it('refuses a bundle containing mock-mode code even if the marker is missing', () => {
    writeFileSync(join(dist, 'assets', 'index-abc.js'), 'x("Mock mode (VITE_MOCK=1): all data is simulated")')
    expect(mockBuildProblems(dist).join()).toMatch(/mock code found/)
    expect(spawnSync('node', [script, dist]).status).toBe(1)
  })

  it('fails when the dist directory does not exist', () => {
    expect(spawnSync('node', [script, join(dist, 'nope')]).status).toBe(1)
  })
})
