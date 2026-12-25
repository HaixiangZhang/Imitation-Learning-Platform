import { ref } from 'vue'
import { useRouter } from 'vue-router'

import type { Action, LaunchPayload } from '../api/types'
import { actionLabels, errorMessage } from '../lib/format'
import { useStudio } from '../stores/studio'
import { useToast } from './useToast'

export function useExperiment(action: Action) {
  const studio = useStudio()
  const router = useRouter()
  const toast = useToast()
  const busy = ref(false)
  const message = ref('')

  async function validate(overrides: Record<string, unknown>) {
    busy.value = true
    message.value = ''
    try {
      const resolved = await studio.validate(overrides)
      message.value = '配置校验通过。硬件与模型兼容性仍需在目标环境验证。'
      toast.push('ok', '配置校验通过')
      return resolved
    } catch (cause) {
      message.value = errorMessage(cause)
      toast.push('error', message.value)
      return null
    } finally {
      busy.value = false
    }
  }

  async function launch(
    overrides: Record<string, unknown>,
    options: Omit<Partial<LaunchPayload>, 'policy' | 'overrides'> = {},
  ) {
    // 推理页同一页内有本地/远程两种任务，允许按次覆盖 action。
    const target = options.action ?? action
    if ((target === 'train' || target === 'inference') && (!studio.selectedPolicy || studio.loading)) {
      message.value = '请先选择策略并等待配置加载。'
      return
    }
    busy.value = true
    message.value = ''
    try {
      const payload: LaunchPayload = { action: target, policy: studio.policy, overrides }
      if (options.trials) payload.trials = options.trials
      if (options.confirm !== undefined) payload.confirm = options.confirm
      if (target === 'inference' && options.local_mode) payload.local_mode = options.local_mode
      if (target === 'remote') {
        payload.execute_remote = options.execute_remote
        payload.remote_token = options.remote_token
      }
      const job = await studio.launch(payload)
      toast.push('ok', target === 'remote' ? '远程推理作业已提交' : `${actionLabels[target] || target}已启动`)
      if (target !== 'record') {
        const destination = { path: '/jobs', query: { id: job.id } }
        try {
          await router.push(destination)
        } catch {
          // 发布后旧页面可能缺少异步脚本。只重新打开已提交的作业，不重试启动请求。
          message.value = '作业已提交，正在重新加载运行记录，请勿重复启动。'
          window.location.replace(router.resolve(destination).href)
        }
      }
      return job
    } catch (cause) {
      message.value = errorMessage(cause)
      toast.push('error', message.value)
    } finally {
      busy.value = false
    }
  }

  return { studio, busy, message, validate, launch }
}
