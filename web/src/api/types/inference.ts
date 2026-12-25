export interface RemotePingRequest {
  url?: string
  token?: string
  timeout_s?: number
}

export interface RemotePingResult {
  ok: boolean
  status: number
  latency_ms: number
  message: string
}

export interface RemotePredictRequest {
  url?: string
  token?: string
  timeout_s?: number
  observations?: Record<string, unknown>
  capture?: boolean
  preview_low_bandwidth?: boolean
}

export interface RemotePredictResult {
  ok: boolean
  action: number[]
  latency_ms: number
  message: string
  raw?: unknown
}
