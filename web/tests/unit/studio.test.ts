import { createPinia, setActivePinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import { api } from '../../src/api/client'
import { useStudio } from '../../src/stores/studio'

it('refreshes the shared list after launch and stop without issuing any hardware request', async () => {
  setActivePinia(createPinia())
  const studio = useStudio()
  const job = { id: 'dry-run', status: 'running', action: 'evaluate' }
  const payload = { action: 'evaluate', policy: 'bc', trials: 'trials.json' } as const
  const post = vi.spyOn(api, 'post').mockResolvedValueOnce(job).mockResolvedValueOnce({ ok: true })
  const get = vi.spyOn(api, 'get').mockResolvedValueOnce([job]).mockResolvedValueOnce([{ ...job, status: 'stopped' }])
  try {
    await studio.launch(payload)
    expect(studio.running).toEqual([job])
    await studio.stop(job.id)
    expect(studio.running).toEqual([])
    expect(post.mock.calls).toEqual([['/launch', payload], ['/stop', { id: job.id }]])
    expect(get.mock.calls).toEqual([['/jobs'], ['/jobs']])
  } finally {
    vi.restoreAllMocks()
  }
})
