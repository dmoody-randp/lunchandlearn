import {describe, expect, it} from 'vitest'
import {fmtCost, fmtDelta, fmtNum, fmtTokens, modelName, timeAgo} from '../src/lib/format.js'

describe('format helpers', () => {
  it.each([
    [0, '0'],
    [999, '999'],
    [1000, '1.0k'],
    [1234, '1.2k'],
    [200000, '200.0k'],
    [undefined, '0'],
    [null, '0'],
  ])('fmtTokens(%s) = %s', (n, out) => expect(fmtTokens(n)).toBe(out))

  it.each([
    [0, '$0.000'],
    [0.5, '$0.500'],
    [0.9994, '$0.999'],
    [1, '$1.00'],
    [12.345, '$12.35'],
    [undefined, '—'],
    [null, '—'],
    ['3', '—'],
  ])('fmtCost(%s) = %s', (n, out) => expect(fmtCost(n)).toBe(out))

  it.each([
    [[3], '3'],
    [[3.14159], '3.1'],
    [[3.14159, 3], '3.142'],
    [[0], '0'],
    [[-2.55], '-2.5'],
    [[undefined], '—'],
    [[null], '—'],
    [['x'], '—'],
  ])('fmtNum(%j) = %s', (args, out) => expect(fmtNum(...args)).toBe(out))

  it.each([
    [0, '+0.0'],
    [4.25, '+4.3'],
    [-4.25, '-4.3'],
    [-0.04, '-0.0'],
    [undefined, '—'],
    [null, '—'],
  ])('fmtDelta(%s) = %s', (n, out) => expect(fmtDelta(n)).toBe(out))

  describe('timeAgo', () => {
    const now = Date.parse('2026-01-10T12:00:00Z')
    const ago = s => new Date(now - s * 1000).toISOString()
    it.each([
      [0, '0s ago'],
      [59, '59s ago'],
      [60, '1m ago'],
      [3599, '59m ago'],
      [3600, '1h ago'],
      [86399, '23h ago'],
      [86400, '1d ago'],
      [86400 * 5, '5d ago'],
    ])('%i seconds -> %s', (s, out) => expect(timeAgo(ago(s), now)).toBe(out))

    it('clamps future timestamps to 0s and returns "" for invalid input', () => {
      expect(timeAgo(ago(-120), now)).toBe('0s ago')
      expect(timeAgo('not a date', now)).toBe('')
      expect(timeAgo('', now)).toBe('')
      expect(timeAgo(undefined, now)).toBe('')
      expect(timeAgo(null, now)).toBe('')
    })
  })

  describe('modelName', () => {
    const models = [{model_key: 'a', display: 'Model A'}, {model_key: 'b', name: 'Named B'}, {model_key: 'c'}]
    it('prefers display, then name, then the key', () => {
      expect(modelName(models, 'a')).toBe('Model A')
      expect(modelName(models, 'b')).toBe('Named B')
      expect(modelName(models, 'c')).toBe('c')
    })
    it('falls back to the key for unknown models, and "?" with no key / no list', () => {
      expect(modelName(models, 'zzz')).toBe('zzz')
      expect(modelName(models, undefined)).toBe('?')
      expect(modelName(null, 'k')).toBe('k')
      expect(modelName(undefined, undefined)).toBe('?')
    })
  })
})
