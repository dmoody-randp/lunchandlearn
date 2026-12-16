import {describe, expect, it} from 'vitest'
import {matchHref, parseRoute} from '../src/lib/router.js'

describe('parseRoute', () => {
  it('defaults to the arena and falls back for unknown routes', () => {
    expect(parseRoute('')).toEqual({name: 'arena', query: {}})
    expect(parseRoute(undefined)).toEqual({name: 'arena', query: {}})
    expect(parseRoute('#/nope')).toEqual({name: 'arena', query: {}})
  })

  it('parses plain routes and queries', () => {
    expect(parseRoute('#/tasks')).toEqual({name: 'tasks', query: {}})
    expect(parseRoute('#/magic?token=abc')).toEqual({name: 'magic', query: {token: 'abc'}})
  })

  it('does not throw on malformed percent-encoding; falls back to the arena route', () => {
    expect(() => parseRoute('#/match/%')).not.toThrow()
    expect(parseRoute('#/match/%')).toEqual({name: 'arena', query: {}})
    expect(parseRoute('#/match/%E0%A4%A?transcript=red')).toEqual({name: 'arena', query: {transcript: 'red'}})
  })

  it('#/match/ without an id is the arena', () => {
    expect(parseRoute('#/match/')).toEqual({name: 'arena', query: {}})
    expect(parseRoute('#/match')).toEqual({name: 'arena', query: {}})
  })

  it('decodes an encoded slash inside the id', () => {
    expect(parseRoute('#/match/a%2Fb')).toEqual({name: 'match', id: 'a/b', query: {}})
  })

  it('reads the transcript filter query', () => {
    expect(parseRoute('#/match/x?transcript=red')).toEqual({name: 'match', id: 'x', query: {transcript: 'red'}})
  })

  it('matchHref round-trips ids that need encoding', () => {
    const href = matchHref('a/b c', 'transcript=blue')
    expect(href).toBe('#/match/a%2Fb%20c?transcript=blue')
    expect(parseRoute(href)).toEqual({name: 'match', id: 'a/b c', query: {transcript: 'blue'}})
  })
})
