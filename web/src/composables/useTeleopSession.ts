import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { cancelTeleopReturn, fetchTeleopStatus, holdTeleop, returnTeleopToZero, stopTeleop } from '../api/teleop'
import type { TeleopStatus } from '../api/types/teleop'
import { errorMessage } from '../lib/format'

export function useTeleopSession() {
  const status = ref<TeleopStatus | null>(null)
  const error = ref('')
  const message = ref('')
  const unavailable = ref(false)
  const now = ref(Date.now())
  const pending = ref<'hold' | 'return' | 'cancel' | 'stop' | null>(null)
  const confirmSession = ref<number | null>(null)
  const active = computed(() => Boolean(status.value?.active))
  const holding = computed(() => active.value && status.value?.phase === 'holding')
  const returning = computed(() => active.value && status.value?.phase === 'returning')
  const live = computed(() => active.value && status.value?.execute && !unavailable.value)
  const canHold = computed(() => live.value && status.value?.phase === 'following')
  const canReturn = computed(() => live.value && holding.value && Number.isFinite(status.value?.started_at))
  const keyboardReady = computed(() => {
    const s = status.value
    return !!s?.active && !pending.value && !unavailable.value &&
      (s.phase === 'keyboard' || (s.phase === 'following' && s.mode === 'hybrid'))
  })

  // 停止优先。切换状态后，旧轮询和旧命令的回包均不能恢复先前的按钮。
  let generation = 0
  let polling: number | null = null
  let timer: number | undefined
  let disposed = false

  function accept(next: TeleopStatus) {
    if (disposed) return
    if (next.return_generation !== status.value?.return_generation || next.phase !== 'holding' || next.started_at !== confirmSession.value) confirmSession.value = null
    if (next.phase !== status.value?.phase || next.started_at !== status.value?.started_at) {
      message.value = active.value && status.value?.execute && !next.active
        ? '真机会话已结束，请现场确认从臂失能状态。'
        : ''
      error.value = ''
    }
    status.value = next
    unavailable.value = false
    if (error.value.startsWith('状态读取失败')) error.value = ''
  }

  async function refresh() {
    if (disposed || polling === generation || pending.value) return
    const id = generation
    polling = id
    try {
      const next = await fetchTeleopStatus()
      if (generation === id) accept(next)
    } catch (cause) {
      if (generation !== id) return
      unavailable.value = true
      confirmSession.value = null
      message.value = ''
      error.value = '状态读取失败：' + errorMessage(cause)
    } finally {
      if (polling === id) polling = null
    }
  }

  function started(next: TeleopStatus) {
    generation++
    accept(next)
  }

  async function command(action: 'hold' | 'return' | 'cancel' | 'stop') {
    if (!active.value || pending.value === 'stop' || (action !== 'stop' && pending.value)) return
    if (action === 'cancel' && (!returning.value || !status.value?.started_at)) return
    if (action === 'hold' && !canHold.value) return
    const session = confirmSession.value
    if (action === 'return' && (!canReturn.value || session === null || session !== status.value?.started_at)) return
    const id = ++generation
    confirmSession.value = null
    pending.value = action
    error.value = ''
    message.value = ''
    try {
      if (action === 'stop') {
        await stopTeleop()
      } else {
        const round = status.value?.return_generation
        const next = action === 'hold' ? await holdTeleop()
          : action === 'cancel' ? await cancelTeleopReturn(status.value!.started_at!, round)
          : await returnTeleopToZero(session!, round)
        if (id === generation) accept(next)
      }
    } catch (cause) {
      if (id !== generation) return
      unavailable.value = true
      error.value = ({ hold: '解除跟随失败', return: '回零请求失败', cancel: '取消回零失败', stop: '停止失败' })[action] + '：' + errorMessage(cause)
    } finally {
      if (id === generation) {
        if (action === 'stop') {
          // 停止请求成功后仍须重新核实设备状态，在此期间不允许回零或步进。
          confirmSession.value = null
          unavailable.value = true
        }
        pending.value = null
        await refresh()
      }
    }
  }

  function visibilityChanged() {
    confirmSession.value = null
    if (!document.hidden) void refresh()
  }

  onMounted(() => {
    void refresh()
    timer = window.setInterval(() => {
      now.value = Date.now()
      if (active.value || unavailable.value) void refresh()
    }, 1000)
    document.addEventListener('visibilitychange', visibilityChanged)
  })
  onBeforeUnmount(() => {
    disposed = true
    generation++
    window.clearInterval(timer)
    document.removeEventListener('visibilitychange', visibilityChanged)
  })

  return { status, active, error, message, now, unavailable, pending, holding, returning, confirmSession,
    canHold, canReturn, keyboardReady, started, command, refresh }
}
