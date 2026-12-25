/**
 * 远端推理连通性检查与单帧预测。
 *
 * 请求由本机后端转发到 `remote.url`，因此 20 秒超时覆盖了远端服务的响应时间；
 * 错误由调用方就地展示，这里统一 silent 避免和页面内的错误提示重复弹 toast。
 */

import { api } from './client'
import type {
  RemotePingRequest,
  RemotePingResult,
  RemotePredictRequest,
  RemotePredictResult,
} from './types/inference'

const REMOTE_TIMEOUT_MS = 20_000

export function pingRemoteInference(payload: RemotePingRequest) {
  return api.post<RemotePingResult>('/inference/remote/ping', payload, {
    timeoutMs: REMOTE_TIMEOUT_MS,
    silent: true,
  })
}

export function predictRemote(payload: RemotePredictRequest) {
  return api.post<RemotePredictResult>('/inference/remote/predict', payload, {
    timeoutMs: REMOTE_TIMEOUT_MS,
    silent: true,
  })
}

export type ConnectionRole = 'host' | 'server'
export interface ConnectionStatus {
  running: boolean
  ready?: boolean | null
  role: ConnectionRole | null
  url: string
  error?: string
}

type ConnectionStart =
  | { role: 'host'; target: string; local_port?: number }
  | { role: 'server'; policy: string; checkpoint: string; device: 'cpu' | 'cuda'; token: string }

const connectionPath = '/inference/connection'
const options = { timeoutMs: REMOTE_TIMEOUT_MS, silent: true }

export const connection = {
  status: () => api.get<ConnectionStatus>(connectionPath, options),
  start: (body: ConnectionStart) => api.post<ConnectionStatus>(connectionPath + '/start', body, options),
  stop: (role: ConnectionRole) => api.post<ConnectionStatus>(connectionPath + '/stop', { role }, options),
}

export interface PairingStatus {
  active: boolean
  seconds: number
  server_fingerprint: string
  fingerprint: string
}

export interface PairingResult {
  target: string
  fingerprint: string
  server_fingerprint: string
}

const pairingPath = '/inference/pairing'
export const pairing = {
  interfaces: () => api.post<{ addresses: string[]; username?: string; tailscale_ip?: string | null }>(pairingPath + '/interfaces', {}, options),
  invite: (address: string, ssh_port: number) =>
    api.post<PairingStatus & { code: string }>(pairingPath + '/invite', { address, ssh_port }, options),
  status: () => api.post<PairingStatus>(pairingPath + '/status', {}, options),
  cancel: () => api.post<PairingStatus>(pairingPath + '/cancel', {}, options),
  approve: (fingerprint: string) => api.post<PairingStatus>(pairingPath + '/approve', { fingerprint }, options),
  join: (code: string) => api.post<PairingResult>(pairingPath + '/join', { code }, options),
}
