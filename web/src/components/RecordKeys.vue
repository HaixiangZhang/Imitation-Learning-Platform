<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'

import { stepRecording } from '../api/jobs'
import { controlRecording, loadRecordState, type EpisodeAction, type RecordAction, type RecordState } from '../api/record'
import type { GripperCommand, JobSummary } from '../api/types'
import { errorMessage } from '../lib/format'
import ArmReturnControls from './ArmReturnControls.vue'
import { KEY_JOINTS } from '../lib/teleopKeys'

const props = defineProps<{ job: JobSummary }>()
const emit = defineEmits<{ gripper: [command: GripperCommand]; cameras: [names: string[]]; closing: [] }>()
const labels = {
  starting: '正在连接', active: '采集中', holding: '已解除跟随，保持当前位置',
  returning: '正在回零', disabled: '已发送失能指令，请现场确认', error: '控制异常', ended: '采集已结束',
}
const state = ref<RecordState>()
const pending = ref<RecordAction>()
const showConfirm = ref(true)
let commandToken = ''
const stepPending = ref(false)
const connectionError = ref('')
const actionError = ref('')
const ready = computed(() => !!state.value?.token && !connectionError.value && !pending.value)
const active = computed(() => ready.value && state.value?.phase === 'active')
const holding = computed(() => ready.value && state.value?.phase === 'holding')
const progress = computed(() => state.value?.phase === 'active' ? state.value.progress : undefined)
const stageLabels = {
  recording: '录制中', reset_pending: '录制完毕，请恢复场景', reset: '录制完毕，请恢复场景',
  retry_reset: '准备重录，请恢复场景', retry: '准备重录', saving: '正在保存',
}
const canAdvance = computed(() => active.value && progress.value &&
  ['recording', 'reset', 'retry_reset'].includes(progress.value.stage))
const showKeys = computed(() => ['keyboard', 'hybrid'].includes(String(props.job.teleop_mode)) ||
  (progress.value && !progress.value.native))
const submitted = ref('')
const episodePending = computed(() => submitted.value === progress.value?.token)

async function episode(action: EpisodeAction) {
  const current = progress.value
  if (!current || !canAdvance.value || episodePending.value) return
  if (action === 'retry' && current.stage === 'retry_reset') return
  submitted.value = current.token
  actionError.value = ''
  try {
    await controlRecording(props.job.id, action, current.token)
  } catch (cause) {
    if (progress.value?.token === current.token) actionError.value = errorMessage(cause)
  } finally {
    window.setTimeout(() => {
      if (submitted.value === current.token) submitted.value = ''
    }, 1500)
  }
}

function episodeKey(event: KeyboardEvent) {
  if (progress.value?.native || !canAdvance.value || event.isComposing ||
      event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return
  const key = event.key.toLowerCase()
  const shortcuts: Record<string, EpisodeAction> = { n: 'next', r: 'retry', escape: 'finish' }
  const action = shortcuts[key]
  if (!action) return
  event.preventDefault()
  if (!event.repeat) void episode(action)
}

let timer: number | undefined
let disposed = false
let generation = 0

// 等待驱动实际进入下一阶段。提交成功不能作为机械臂已保持或已失能的依据。
async function refresh() {
  const version = generation
  try {
    const next = await loadRecordState(props.job.id)
    if (disposed || version !== generation) return
    if (next.phase === 'disabled' || next.phase === 'ended') {
      emit('closing')
      return
    }
    if (next.phase === 'holding' && next.token !== state.value?.token) showConfirm.value = true
    // 另一页面可能已取消回零，本页在两次轮询之间错过了 returning。
    const newHold = next.phase === 'holding' && !!next.token && next.token !== commandToken
    if (next.phase === 'error'
      || ((pending.value === 'cancel' || pending.value === 'return') && newHold)
      || (pending.value === 'hold' && next.phase === 'holding')
      || (pending.value === 'return' && next.phase === 'returning')) pending.value = undefined
    state.value = next
    connectionError.value = ''
    emit('cameras', next.cameras ?? [])
  } catch (cause) {
    if (disposed || version !== generation) return
    connectionError.value = `控制状态不可用，正在重试。请检查现场安全。\n${errorMessage(cause)}`
  } finally {
    if (!disposed) timer = window.setTimeout(refresh, 600)
  }
}

onMounted(refresh)
onUnmounted(() => {
  disposed = true
  window.clearTimeout(timer)
})

async function send(action: RecordAction) {
  const token = state.value?.token ?? ''
  if ((!token && action !== 'disable') || disposed || pending.value === 'disable') return
  if (action === 'hold' && !active.value) return
  if (action === 'return' && (!holding.value || !showConfirm.value)) return
  if (action === 'cancel' && (!ready.value || state.value?.phase !== 'returning')) return
  const version = ++generation
  commandToken = token
  actionError.value = ''
  pending.value = action
  try {
    await controlRecording(props.job.id, action, token, action === 'return')
  } catch (cause) {
    if (disposed || version !== generation) return
    actionError.value = `指令未确认，请核对设备状态。\n${errorMessage(cause)}`
    pending.value = undefined
    connectionError.value = '正在重新确认状态…'
  }
}

async function recordKey(event: KeyboardEvent) {
  if (!active.value || event.altKey || event.ctrlKey || event.metaKey || event.isComposing) return
  const key = event.key.toLowerCase()
  if (props.job.teleop_mode === 'hybrid' && (key === 'o' || key === 'c')) {
    event.preventDefault()
    if (!event.repeat) emit('gripper', key === 'o' ? 'open' : 'close')
    return
  }
  const mapping = KEY_JOINTS[key]
  if (props.job.teleop_mode !== 'keyboard' || !mapping) return
  event.preventDefault()
  if (event.repeat || stepPending.value) return
  stepPending.value = true
  try {
    await stepRecording(props.job.id, ...mapping)
  } catch {
    // API 客户端提示失败，不自动重试运动命令。
  } finally {
    stepPending.value = false
  }
}
</script>

<template>
  <section class="record-control">
    <div class="actions">
      <strong>{{ state ? labels[state.phase] : '正在读取控制状态…' }}</strong>
      <button
        v-if="state?.phase === 'active'" class="btn" type="button" :disabled="!active" @click="send('hold')"
      >{{ pending === 'hold' ? '正在解除跟随…' : '解除跟随并保持' }}</button>
      <button
        v-if="job.record_control !== false && (!state || !['disabled', 'ended'].includes(state.phase))"
        type="button" class="btn danger" :disabled="pending === 'disable'" @click="send('disable')"
      >{{ pending === 'disable' ? '正在失能…' : '立即失能' }}</button>
    </div>
    <p class="note">解除跟随或失能将结束本次录制，未完成的轨迹可能丢失。软件失能不能替代硬件急停。发生危险时请立即按下急停。</p>
    <p v-if="connectionError || actionError || state?.error" class="error-text" role="alert">
      {{ connectionError || actionError || state?.error }}
    </p>

    <div v-if="progress" class="episode" :class="{ resetting: progress.stage.includes('reset') }">
      <div class="actions" role="status">
        <strong>第{{ progress.episode }}条：{{ stageLabels[progress.stage] }}</strong>
        <span class="count">本次 {{ progress.index }} / {{ progress.total }}</span>
      </div>
      <div v-if="canAdvance" class="shortcuts">
        <button type="button" :disabled="episodePending" @click="episode('next')">
          <kbd>{{ progress.native ? '→' : 'N' }}</kbd>{{ progress.stage === 'recording' ? '提前完成本条' : '场景已恢复' }}
        </button>
        <button v-if="progress.stage !== 'retry_reset'" type="button" :disabled="episodePending" @click="episode('retry')">
          <kbd>{{ progress.native ? '←' : 'R' }}</kbd>重录本条
        </button>
        <button type="button" :disabled="episodePending" @click="episode('finish')">
          <kbd>Esc</kbd>结束采集
        </button>
      </div>
      <p v-if="canAdvance && !progress.native" class="note">点击下方键盘控制区后可使用快捷键。</p>
    </div>
    <template v-if="state?.phase === 'holding'">
      <ArmReturnControls
        v-if="showConfirm && !connectionError" :key="state.token" require-check :disabled="!holding"
        @cancel="showConfirm = false" @confirm="send('return')"
      />
      <div v-else-if="holding" class="actions">
        <span>从臂仍在使能，继续保持当前位置。</span>
        <button class="btn" type="button" @click="showConfirm = true">回零并失能</button>
      </div>
    </template>
    <div v-if="state?.phase === 'returning'" class="actions">
      <span>{{ pending === 'cancel' ? '等待从臂重新保持，请远离回程路径。' : '请远离回程路径。' }}</span>
      <button type="button" class="btn" :disabled="!ready" @click="send('cancel')">取消回零</button>
    </div>
    <div v-if="active && job.gripper && job.teleop_mode !== 'keyboard'" class="actions">
      <span>夹爪控制</span>
      <button class="btn" type="button" @click="emit('gripper', 'open')">张开</button>
      <button class="btn" type="button" @click="emit('gripper', 'close')">闭合</button>
      <button class="btn ghost" type="button" @click="emit('gripper', 'toggle')">切换</button>
    </div>
    <div
      v-if="active && showKeys"
      class="record-keys" tabindex="0" @keydown="episodeKey($event); recordKey($event)"
    >
      <b>点击此处启用键盘控制，移开焦点即停用。</b>
      <div v-if="job.teleop_mode === 'hybrid'">O 张开夹爪 · C 闭合夹爪</div>
      <div v-else-if="job.teleop_mode === 'keyboard'">每按一次步进一步。关节 1–6 依次使用 ←/→、↑/↓、A/D、W/S、Q/E、Z/X，夹爪使用 [ / ]。</div>
    </div>
  </section>
</template>

<style scoped>
.record-control { display: grid; gap: 10px; font-size: 13px; min-width: 0; overflow-wrap: anywhere; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.actions > :first-child { margin-right: auto; }
.episode { display: grid; gap: 10px; padding: 13px; background: var(--sage-soft); border-radius: var(--radius-sm); }
.episode.resetting { background: var(--bone); }
.episode strong { font-size: 15px; }
.count { font-size: 12px; color: var(--ink-soft); font-variant-numeric: tabular-nums; }
.shortcuts { display: flex; gap: 6px 14px; flex-wrap: wrap; }
.shortcuts button { display: inline-flex; align-items: center; gap: 6px; min-height: 30px; font: inherit; font-size: 12px; cursor: pointer; color: var(--ink-soft); padding: 0; background: transparent; border: 0; }
.shortcuts button:disabled { opacity: .55; cursor: default; }
.shortcuts kbd { background: var(--paper); border: 1px solid var(--line-strong); border-bottom-width: 2px; border-radius: 5px; min-width: 26px; padding: 3px 6px; font: 12px var(--font-mono); }
.shortcuts button:hover:enabled kbd { border-color: var(--sage); }
.record-keys { padding: 12px; border: 1px dashed var(--line-strong); border-radius: var(--radius-sm); line-height: 1.7; cursor: pointer; }
.record-keys:focus { outline: 2px solid var(--sage); background: var(--bone); }
</style>
