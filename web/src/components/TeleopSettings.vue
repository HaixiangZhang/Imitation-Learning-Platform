<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { fetchTeleopSettings, saveTeleopSettings, type TeleopSettings } from '../api/teleop'
import { errorMessage } from '../lib/format'

defineProps<{ disabled: boolean }>()
const emit = defineEmits<{ blocked: [boolean]; saved: [] }>()
const groups = [
  ['启动与跟随', [
    ['teleoperator.freq', '跟随频率 (Hz)'],
    ['teleop.startup_max_error_rad', '主从最大角差 (rad)'],
    ['safety.follow_max_lead_rad', '六轴最大目标距离 (rad)'],
    ['teleop.leader_read_retries', '主臂额外重试次数', 0],
    ['teleop.leader_timeout_s', '主臂读取总时限 (s)'],
    ['teleop.step', '键盘步长'],
    ['teleop.max_delta', '键盘单步上限'],
  ]],
  ['保持与回零', [
    ['teleop.hold_feedback_timeout_s', '从臂反馈时限 (s)'],
    ['teleop.hold_gripper_tolerance', '夹爪开度容差'],
    ['teleop.return_speed_rad_s', '回零速度上限 (rad/s)'],
    ['teleop.return_tolerance_rad', '到位角度容差 (rad)'],
    ['teleop.return_settle_speed_rad_s', '到位速度上限 (rad/s)'],
    ['teleop.return_settle_frames', '连续到位帧数', 2],
    ['teleop.return_stall_s', '单轴停滞时限 (s)'],
    ['teleop.return_timeout_s', '回零总时限 (s)'],
  ]],
] as const
const original = ref<TeleopSettings>()
const draft = ref<Record<string, number>>({})
const busy = ref(false)
const message = ref('')
const error = ref('')
const changes = computed(() => Object.fromEntries(
  Object.entries(draft.value).filter(([key, value]) => value !== original.value?.values[key]),
))
const dirty = computed(() => Object.keys(changes.value).length > 0)
watch(() => busy.value || dirty.value, value => emit('blocked', value))
onBeforeUnmount(() => emit('blocked', false))

async function sync(save = false) {
  if (busy.value) return
  busy.value = true
  message.value = error.value = ''
  try {
    const result = save && original.value
      ? await saveTeleopSettings(original.value.revision, changes.value)
      : await fetchTeleopSettings()
    original.value = result
    draft.value = { ...result.values }
    if (save) {
      message.value = '已写入配置，下次启动生效。请重新检查连接并确认现场安全。'
      emit('saved')
    }
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}

function open(event: Event) {
  if ((event.target as HTMLDetailsElement).open && !dirty.value) void sync()
}
</script>

<template>
  <details @toggle="open">
    <summary>遥操作参数{{ dirty ? ' · 未保存' : '' }}</summary>
    <form v-if="original" @submit.prevent="sync(true)">
      <p class="note">保存会更新共享 YAML。目标距离越大，停止前可能继续移动的距离越长。回零速度不改变跟随速度，实际运动仍受驱动和安全步长限制。</p>
      <fieldset v-for="[name, fields] in groups" :key="name" :disabled="busy || disabled">
        <legend>{{ name }}</legend>
        <label v-for="[key, label, minimum] in fields" :key="key" :title="key">
          {{ label }}
          <input v-model.number="draft[key]" type="number" required :min="minimum ?? 0"
            :step="minimum === undefined ? 'any' : 1" />
        </label>
      </fieldset>
      <button class="btn" :disabled="disabled || busy || !dirty">保存参数</button>
      <button type="button" class="btn ghost" :disabled="disabled || busy" @click="sync()">放弃修改并重载</button>
    </form>
    <p v-if="busy" role="status">正在同步参数…</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="message && !dirty" role="status">{{ message }}</p>
    <p v-if="dirty" class="note">启动或检查连接前，请保存参数或放弃修改。</p>
  </details>
</template>

<style scoped>
summary { cursor: pointer; font-weight: 600; }
fieldset { border: 0; padding: 0; margin: 12px 0; min-width: 0; }
legend { font-weight: 600; padding: 0; }
label { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 8px; }
input { width: 7em; max-width: 42%; padding: 6px; }
button { margin: 0 6px 6px 0; }
[role=alert] { color: var(--danger, #b33022); }
</style>
