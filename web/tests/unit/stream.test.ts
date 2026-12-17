import { afterEach, expect, it, vi } from 'vitest'
import { openJobStream } from '../../src/api/stream'

class FakeSource extends EventTarget {
  static latest: FakeSource
  close = vi.fn()
  onmessage?: (event: MessageEvent) => void
  onerror?: () => void

  constructor(public url: string) {
    super()
    FakeSource.latest = this
  }
}

afterEach(() => vi.unstubAllGlobals())

it('resumes by byte offset and ignores queued events after closing', () => {
  vi.stubGlobal('EventSource', FakeSource)
  const handlers = { onChunk: vi.fn(), onEnd: vi.fn(), onMetrics: vi.fn(), onError: vi.fn() }
  const close = openJobStream('job 1', 70000, handlers)
  const source = FakeSource.latest
  expect(source.url).toBe('/api/jobs/job%201/logs?offset=70000')
  const message = new MessageEvent('message', { data: '{"chunk":"中文"}' })
  source.onmessage?.(message)
  source.dispatchEvent(new MessageEvent('metrics', { data: '[{"loss":0.1}]' }))
  expect(handlers.onMetrics).toHaveBeenCalledWith([{ loss: 0.1 }])
  source.dispatchEvent(new MessageEvent('end', { data: '{"status":"completed"}' }))
  expect(handlers.onEnd).toHaveBeenCalledWith('completed')
  close()
  source.onmessage?.(message)
  source.onerror?.()
  expect(handlers.onChunk).toHaveBeenCalledExactlyOnceWith('中文')
  expect(handlers.onError).not.toHaveBeenCalled()
  expect(source.close).toHaveBeenCalledTimes(1)
})

it('hands reconnection back to the view exactly once', () => {
  vi.stubGlobal('EventSource', FakeSource)
  const onError = vi.fn()
  openJobStream('job', 0, { onChunk: vi.fn(), onEnd: vi.fn(), onError })
  FakeSource.latest.onerror?.()
  FakeSource.latest.onerror?.()
  expect(onError).toHaveBeenCalledTimes(1)
  expect(FakeSource.latest.close).toHaveBeenCalledTimes(1)
})
