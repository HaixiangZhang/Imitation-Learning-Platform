import { useToast } from '../composables/useToast'

export const DEFAULT_TIMEOUT_MS = 15000

export interface RequestOptions {
  /** 覆盖默认超时；传 0 表示不限制。 */
  timeoutMs?: number
  /** 不弹统一错误 toast，由调用方自行处理（健康轮询、可选接口探测等）。 */
  silent?: boolean
}

export class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

let lastNotice = { text: '', at: 0 }

function notify(text: string) {
  const now = Date.now()
  if (text === lastNotice.text && now - lastNotice.at < 4000) return
  lastNotice = { text, at: now }
  useToast().push('error', text)
}

function toApiError(cause: unknown, timedOut: boolean, timeoutMs: number): ApiError {
  if (cause instanceof ApiError) return cause
  if (timedOut) {
    return new ApiError(`请求超时（${Math.round(timeoutMs / 1000)} 秒），请确认服务仍在运行`, 0)
  }
  if (cause instanceof DOMException && cause.name === 'AbortError') {
    return new ApiError('请求已取消', 0)
  }
  if (cause instanceof TypeError) {
    return new ApiError('无法连接本地服务，请确认后端进程已启动', 0)
  }
  const message = cause instanceof Error ? cause.message : String(cause)
  return new ApiError(message, 0)
}

async function request<T>(path: string, init?: RequestInit, options: RequestOptions = {}): Promise<T> {
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS
  const controller = new AbortController()
  let timedOut = false
  const timer =
    timeoutMs > 0
      ? window.setTimeout(() => {
          timedOut = true
          controller.abort()
        }, timeoutMs)
      : 0

  try {
    const response = await fetch('/api' + path, {
      ...init,
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    })
    const data = await response.json().catch(() => ({}))
    if (!response.ok) {
      const message = (data as { error?: string }).error
      throw new ApiError(message || `请求失败（${response.status}）`, response.status)
    }
    return data as T
  } catch (cause) {
    const error = toApiError(cause, timedOut, timeoutMs)
    if (!options.silent) notify(error.message)
    throw error
  } finally {
    window.clearTimeout(timer)
  }
}

export const api = {
  get<T>(path: string, options?: RequestOptions) {
    return request<T>(path, undefined, options)
  },
  post<T>(path: string, body: unknown, options?: RequestOptions) {
    return request<T>(path, { method: 'POST', body: JSON.stringify(body) }, options)
  },
}
