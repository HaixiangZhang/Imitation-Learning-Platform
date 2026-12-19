/**
 * 运行记录删除接口。
 *
 * 运行中的任务不会被删除，后端以 `skipped` 返回原因；业务结果由调用方展示，
 * 这里统一用 silent 避免和页面内的提示重复弹 toast。
 */

import { api } from './client'

export interface JobDeleteSkipped {
  id: string
  reason: 'running' | 'missing'
}

export interface JobDeleteResult {
  ok: boolean
  deleted: string[]
  skipped: JobDeleteSkipped[]
}

export function deleteJobs(ids: string[]) {
  return api.post<JobDeleteResult>('/jobs/delete', { ids }, { silent: true })
}

export function stepRecording(id: string, joint: number, direction: -1 | 1) {
  return api.post('/jobs/' + encodeURIComponent(id) + '/step', { joint, direction }, { timeoutMs: 1000 })
}
