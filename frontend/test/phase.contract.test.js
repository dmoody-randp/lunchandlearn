// Contract between the harness (progress.json "phase") and the UI. The golden fixture is shared with
// harness/tests/test_progress_phases.py, which asserts the harness emits exactly this set of phases.
import {readFileSync} from 'node:fs'
import {resolve} from 'node:path'
import {beforeEach, describe, expect, it} from 'vitest'
import {createClient} from '../src/lib/api.js'
import {createMockFetch} from '../src/lib/mock.js'
import {fighterPhase, showsHeartbeat} from '../src/lib/phase.js'
import {saveSession} from '../src/lib/session.js'

const fixture = JSON.parse(
  readFileSync(resolve(process.cwd(), '../harness/tests/fixtures/progress_phases.json'), 'utf8'),
)
const running = progress => ({status: 'running', progress: {red: progress, blue: null}})
const prog = phase => ({phase, started_at: '2026-05-01T12:00:00Z', turns: 1, tool_calls: 0, tokens: 1, last_action: 'x', updated_at: '2026-05-01T12:00:00Z'})

describe('harness <-> frontend progress phase contract', () => {
  it('the fixture lists the phases the harness can emit', () => {
    expect(fixture.phases.length).toBeGreaterThan(0)
    expect(Object.keys(fixture.frontend_phase).sort()).toEqual([...fixture.phases].sort())
  })

  it('fighterPhase handles every fixture phase (and maps it to the documented UI phase)', () => {
    for (const phase of fixture.phases) {
      const got = fighterPhase(running(prog(phase)), 'red')
      expect(got.phase, `harness phase ${phase}`).toBe(fixture.frontend_phase[phase])
      expect(got.label).toBeTruthy()
    }
  })

  it('only starting/running UI phases show a heartbeat; the finishing phase never does', () => {
    const shown = fixture.phases.filter(p => showsHeartbeat(fixture.frontend_phase[p]))
    expect(shown.sort()).toEqual(['running', 'starting'])
    expect(showsHeartbeat('finishing')).toBe(false)
  })

  describe('mock backend', () => {
    let clock
    let api
    beforeEach(() => {
      localStorage.clear()
      clock = Date.now()
      api = createClient({fetchImpl: createMockFetch({now: () => clock})})
    })

    // Plans are derived from a random match id; ~1 in 9 matches have equal turn counts for both sides and never show a
    // lone finished corner, so keep creating matches until one does (P(10 equal in a row) is negligible).
    async function playStaggeredMatch() {
      saveSession(await api.redeem('demo'))
      const [task] = await api.tasks()
      for (let attempt = 0; attempt < 10; attempt++) {
        const m = await api.createMatch({task_id: task.task_id, red: 'ergo', blue: 'opus-5-5', judge_model_key: 'opus-5-5', judge_mode: 'single'})
        const polls = []
        for (let i = 0; i < 200; i++) {
          clock += 500
          const cur = await api.match(m.match_id)
          polls.push(cur)
          if (['judging', 'complete', 'failed'].includes(cur.status)) break
        }
        const staggered = polls.some(
          p => p.status === 'running' && ['red', 'blue'].some(s => p.progress[s]?.phase === 'done') && ['red', 'blue'].some(s => p.progress[s]?.phase === 'running'),
        )
        if (staggered) return polls
      }
      throw new Error('mock never produced a match where one side finished before the other')
    }

    it('emits only fixture phases over a whole match, including done for an exhausted side', async () => {
      const polls = await playStaggeredMatch()
      const seen = new Set()
      let finishingWhileRunning = false
      for (const cur of polls) {
        for (const side of ['red', 'blue']) {
          const p = cur.progress?.[side]
          if (!p) continue
          seen.add(p.phase)
          if (cur.status === 'running' && fighterPhase(cur, side).phase === 'finishing') finishingWhileRunning = true
        }
      }
      expect(seen.size).toBeGreaterThan(0)
      for (const phase of seen) expect(fixture.phases, `mock phase ${phase}`).toContain(phase)
      expect(seen.has('done')).toBe(true)
      expect(finishingWhileRunning).toBe(true)
    })

    it('a done side stops its heartbeat: updated_at freezes once it is done', async () => {
      const polls = (await playStaggeredMatch()).filter(p => p.status === 'running' && p.progress)
      const doneSide = ['red', 'blue'].find(s => polls.some(p => p.progress[s]?.phase === 'done'))
      const donePolls = polls.filter(p => p.progress[doneSide]?.phase === 'done')
      expect(new Set(donePolls.map(p => p.progress[doneSide].updated_at)).size).toBe(1)
      expect(donePolls[0].progress[doneSide].last_action).toBe('finished')
    })
  })
})
