import { expect, it } from 'vitest'
import { logTail } from '../../src/lib/logTail'

it('keeps a single bounded tail across the snapshot and subsequent SSE events', () => {
  let log = logTail('', '最初日志')
  for (let index = 0; index < 100; index++) log = logTail(log, '中'.repeat(1000))
  expect(log).toBe('中'.repeat(60_000))
  expect(logTail(log, '行'.repeat(90_000))).toBe('行'.repeat(60_000))
})

it('does not split surrogate pairs when removing old text', () => {
  const rest = 'x'.repeat(59_999)
  expect(logTail('旧🦾', rest)).toBe(rest)
  expect(logTail('🦾', rest.slice(1))).toBe('🦾' + rest.slice(1))
})
