import { api } from './client'

export interface RecordSettings {
  revision: string
  values: Record<string, unknown>
  history: { instructions: string[]; dataset_names: string[] }
}

export function loadRecordSettings() {
  return api.get<RecordSettings>('/record/settings', { silent: true })
}

export function saveRecordSettings(revision: string, changes: Record<string, unknown>) {
  return api.post<RecordSettings>('/record/settings', { revision, changes }, { silent: true })
}

export type EpisodeAction = 'next' | 'retry' | 'finish'
export interface RecordProgress {
  stage: 'recording' | 'reset_pending' | 'reset' | 'retry_reset' | 'saving' | 'retry'
  episode: number
  index: number
  total: number
  native: boolean
  token: string
}

export interface RecordState {
  progress?: RecordProgress
  phase: 'starting' | 'active' | 'holding' | 'returning' | 'disabled' | 'error' | 'ended'
  token: string
  error?: string
  cameras: string[]
}

export type RecordAction = 'hold' | 'return' | 'cancel' | 'disable'

export function loadRecordState(id: string) {
  return api.get<RecordState>(`/jobs/${encodeURIComponent(id)}/record`, { silent: true, timeoutMs: 2000 })
}

export function controlRecording(id: string, action: RecordAction | EpisodeAction, token: string, confirm = false) {
  return api.post<{ ok: boolean }>(
    `/jobs/${encodeURIComponent(id)}/record`,
    { action, token, ...(confirm ? { confirm } : {}) },
    { silent: true },
  )
}

export function deleteRecordHistory(revision: string, field: string, value: string) {
  return api.post<RecordSettings>('/record/history/delete', { revision, field, value, confirm: true }, { silent: true })
}
