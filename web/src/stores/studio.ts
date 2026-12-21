import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import { ApiError, api } from '../api/client'
import type {
  Artifacts,
  CommandPayload,
  CommandResult,
  Config,
  DatasetPreview,
  DatasetScan,
  GripperCommand,
  JobDetail,
  JobSummary,
  LaunchPayload,
  TerminalResult,
} from '../api/types'
import type { RuntimeInfo } from '../api/types/runtime'
import { useToast } from '../composables/useToast'
import { errorMessage } from '../lib/format'

const HEALTH_POLL_MS = 10_000
const HEALTH_TIMEOUT_MS = 8_000
const RUNTIME_TIMEOUT_MS = 35_000

export type ServiceHealth = 'unknown' | 'online' | 'offline'
export type RuntimeStatus = 'idle' | 'loading' | 'ready' | 'unavailable' | 'error'

export const useStudio = defineStore('studio', () => {
  const policies = ref<string[]>([])
  // 非模型页面仍需加载共享配置。仅显式选择后允许训练与本地推理。
  const policy = ref('bc')
  const selectedPolicy = ref('')
  const config = ref<Config>({})
  const jobs = ref<JobSummary[]>([])
  const loading = ref(false)
  const error = ref('')

  const running = computed(() => jobs.value.filter((job) => job.status === 'running'))

  const health = ref<ServiceHealth>('unknown')
  const healthError = ref('')
  const healthCheckedAt = ref(0)
  const runtime = ref<RuntimeInfo | null>(null)
  const runtimeStatus = ref<RuntimeStatus>('idle')
  const runtimeError = ref('')

  let healthTimer: number | undefined

  function clearError() {
    error.value = ''
  }

  async function checkHealth() {
    try {
      await api.get<{ ok: boolean }>('/health', {
        timeoutMs: HEALTH_TIMEOUT_MS,
        silent: true,
      })
      if (health.value === 'offline') useToast().push('ok', '服务已恢复连接')
      health.value = 'online'
      healthError.value = ''
    } catch (cause) {
      health.value = 'offline'
      healthError.value = errorMessage(cause)
    } finally {
      healthCheckedAt.value = Date.now()
    }
  }

  function onVisibilityChange() {
    if (document.visibilityState === 'visible') void checkHealth()
  }

  function startHealthPolling() {
    if (healthTimer !== undefined) return
    document.addEventListener('visibilitychange', onVisibilityChange)
    void checkHealth()
    healthTimer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void checkHealth()
    }, HEALTH_POLL_MS)
  }

  function stopHealthPolling() {
    if (healthTimer !== undefined) {
      window.clearInterval(healthTimer)
      healthTimer = undefined
    }
    document.removeEventListener('visibilitychange', onVisibilityChange)
  }

  async function loadRuntime(action?: 'scan' | 'bind') {
    if (runtimeStatus.value === 'loading') return
    runtimeStatus.value = 'loading'
    runtimeError.value = ''
    try {
      const options = { timeoutMs: RUNTIME_TIMEOUT_MS, silent: true }
      runtime.value = action
        ? await api.post<RuntimeInfo>('/runtime/' + action, {}, options)
        : await api.get<RuntimeInfo>('/runtime', options)
      runtimeStatus.value = 'ready'
    } catch (cause) {
      if (cause instanceof ApiError && (cause.status === 404 || cause.status === 405)) {
        runtimeStatus.value = 'unavailable'
        runtimeError.value = '当前服务端未提供 /api/runtime 接口'
      } else {
        runtimeStatus.value = 'error'
        runtimeError.value = errorMessage(cause)
      }
    }
  }

  async function init() {
    loading.value = true
    try {
      const [policyList, resolved, jobList] = await Promise.all([
        api.get<string[]>('/policies'),
        api.get<Config>(`/config?policy=${encodeURIComponent(policy.value)}`),
        api.get<JobSummary[]>('/jobs'),
      ])
      policies.value = policyList
      config.value = resolved
      jobs.value = jobList
      error.value = ''
    } catch (cause) {
      error.value = errorMessage(cause)
    } finally {
      loading.value = false
    }
  }

  async function loadConfig() {
    try {
      config.value = await api.get<Config>(`/config?policy=${encodeURIComponent(policy.value)}`)
      error.value = ''
    } catch (cause) {
      error.value = errorMessage(cause)
      throw cause
    }
  }

  let selectionVersion = 0
  function clearSelection() {
    selectionVersion++
    selectedPolicy.value = ''
  }

  async function setPolicy(value: string) {
    const version = selectionVersion
    if (loading.value) return
    loading.value = true
    try {
      if (value && value !== policy.value) {
        const next = await api.get<Config>(`/config?policy=${encodeURIComponent(value)}`)
        if (version !== selectionVersion) return
        policy.value = value
        config.value = next
      }
      selectedPolicy.value = value
    } finally {
      loading.value = false
    }
  }

  async function loadJobs() {
    try {
      jobs.value = await api.get<JobSummary[]>('/jobs')
    } catch (cause) {
      error.value = errorMessage(cause)
    }
  }

  async function launch(payload: LaunchPayload) {
    const job = await api.post<JobSummary>('/launch', payload)
    await loadJobs()
    return job
  }

  async function stop(id: string) {
    await api.post<{ ok: boolean }>('/stop', { id })
    await loadJobs()
  }

  async function setGripper(id: string, command: GripperCommand) {
    return api.post<{ ok: boolean; command: string; file: string }>(
      `/jobs/${encodeURIComponent(id)}/gripper`,
      { command },
    )
  }

  async function validate(overrides: Record<string, unknown>) {
    return api.post<Config>('/validate', { policy: policy.value, overrides })
  }

  async function command(payload: CommandPayload) {
    return api.post<CommandResult>('/command', payload)
  }

  async function terminal(payload: CommandPayload) {
    return api.post<TerminalResult>('/terminal', payload)
  }

  async function datasetPreview(payload: { policy: string; root?: string }) {
    return api.post<DatasetPreview>('/dataset/preview', payload)
  }

  async function scanDatasets() {
    return api.get<DatasetScan>('/dataset/scan')
  }

  async function artifacts() {
    return api.get<Artifacts>(`/artifacts?policy=${encodeURIComponent(policy.value)}`)
  }

  async function detail(id: string) {
    return api.get<JobDetail>(`/detail?id=${encodeURIComponent(id)}`)
  }

  return {
    policies,
    selectedPolicy,
    policy,
    config,
    jobs,
    loading,
    error,
    running,
    health,
    healthError,
    healthCheckedAt,
    runtime,
    runtimeStatus,
    runtimeError,
    init,
    loadConfig,
    setPolicy,
    clearSelection,
    loadJobs,
    launch,
    stop,
    setGripper,
    validate,
    command,
    terminal,
    datasetPreview,
    scanDatasets,
    artifacts,
    detail,
    clearError,
    checkHealth,
    startHealthPolling,
    stopHealthPolling,
    loadRuntime,
  }
})
