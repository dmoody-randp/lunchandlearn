#!/usr/bin/env node
// Refuses a dist/ that was built with VITE_MOCK=1 (auto-signs-in, fake API, no backend).
// Used by `npm run build:prod` and meant to be run by the B8 deploy script before syncing
// dist/ to the site bucket:   node frontend/scripts/assert-not-mock.mjs [dist-dir]
// Exit 0 = production-safe, 1 = mock build (or unusable dist), 2 = bad usage.
import {existsSync, readdirSync, readFileSync, statSync} from 'node:fs'
import {join, resolve} from 'node:path'
import {fileURLToPath} from 'node:url'

export const MOCK_MARKER = '.mock-build'
// Strings that only exist in a bundle that includes the mock API / mock-mode banner.
const MOCK_SIGNATURES = ['Mock mode (VITE_MOCK=1)', '[mock-fail]']

function walk(dir) {
  return readdirSync(dir).flatMap(name => {
    const p = join(dir, name)
    return statSync(p).isDirectory() ? walk(p) : [p]
  })
}

/** Returns a list of reasons the dist is a mock build (empty = OK). Throws if dist is missing. */
export function mockBuildProblems(dist) {
  if (!existsSync(dist) || !statSync(dist).isDirectory()) throw new Error(`dist directory not found: ${dist}`)
  const problems = []
  if (existsSync(join(dist, MOCK_MARKER))) problems.push(`marker file ${MOCK_MARKER} present`)
  for (const file of walk(dist).filter(f => /\.(js|html)$/.test(f))) {
    const text = readFileSync(file, 'utf8')
    for (const sig of MOCK_SIGNATURES) if (text.includes(sig)) problems.push(`mock code found in ${file} ("${sig}")`)
  }
  return problems
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const dist = resolve(process.argv[2] || 'dist')
  let problems
  try {
    problems = mockBuildProblems(dist)
  } catch (e) {
    console.error(`assert-not-mock: ${e.message}`)
    process.exit(1)
  }
  if (problems.length) {
    console.error(`assert-not-mock: REFUSING ${dist} — this is a VITE_MOCK build:\n  - ${problems.join('\n  - ')}`)
    console.error('Rebuild without VITE_MOCK (npm run build:prod) before deploying.')
    process.exit(1)
  }
  console.log(`assert-not-mock: ${dist} is not a mock build`)
}
