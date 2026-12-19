/**
 * 遥操作会话接口：启动、保持、回零、停止、状态轮询与键盘步进。
 *
 * 启动必须带 `confirm=true`；`execute=false` 只演练。`step` 仅用于键盘步进或自定义夹爪。
 * 业务错误（未确认、未启动、模式不符）由页面就地展示，这里 silent。
 */

import { api } from './client'
import type {
  TeleopMode,
  TeleopStartRequest,
  TeleopStartResult,
  TeleopStatus,
  TeleopStepResult,
  TeleopStopResult,
} from './types/teleop'

export function checkTeleop(mode: TeleopMode) {
  return api.post<{ ok: boolean; checks: { ok: boolean; message: string }[] }>(
    '/teleop/check?mode=' + mode, {}, { silent: true, timeoutMs: 0 },
  )
}

export function startTeleop(payload: TeleopStartRequest) {
  return api.post<TeleopStartResult>('/teleop/start', payload, { silent: true, timeoutMs: 0 })
}

export function holdTeleop() {
  return api.post<TeleopStatus>('/teleop/hold', undefined, { silent: true })
}

export function returnTeleopToZero(startedAt: number, generation = 0) {
  return api.post<TeleopStatus>('/teleop/return-zero', { confirm: true, started_at: startedAt, ...(generation ? { generation } : {}) }, { silent: true })
}

export function cancelTeleopReturn(startedAt: number, generation = 0) {
  return api.post<TeleopStatus>('/teleop/cancel-return', { started_at: startedAt, generation }, { silent: true })
}

export function stopTeleop() {
  return api.post<TeleopStopResult>('/teleop/stop', {}, { silent: true })
}

export function fetchTeleopStatus() {
  return api.get<TeleopStatus>('/teleop/status', { silent: true, timeoutMs: 5000 })
}

export function stepTeleop(joints: Record<string, number>) {
  return api.post<TeleopStepResult>('/teleop/step', { joints }, { silent: true })
}

export interface TeleopSettings {
  revision: string
  values: Record<string, number>
}

export function fetchTeleopSettings() {
  return api.get<TeleopSettings>('/teleop/settings', { silent: true })
}

export function saveTeleopSettings(revision: string, changes: Record<string, number>) {
  return api.post<TeleopSettings>('/teleop/settings', { revision, changes }, { silent: true })
}
