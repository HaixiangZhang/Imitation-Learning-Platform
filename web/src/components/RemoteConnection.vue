<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { connection, type ConnectionRole, type ConnectionStatus } from '../api/inference'
import { errorMessage } from '../lib/format'

const props = defineProps<{
  role: ConnectionRole
  disabled: boolean
  policy: string
  checkpoint: string
  device: string
}>()
const emit = defineEmits<{
  connected: [url: string]
  reset: []
}>()
const pending = defineModel<boolean>('pending', { required: true })
const target = ref('')
const token = ref('')
const state = ref<ConnectionStatus>()
const error = ref('')
const server = computed(() => props.role === 'server')
const canStart = computed(() => server.value
  ? props.policy && props.checkpoint.trim() && token.value && ['cpu', 'cuda'].includes(props.device)
  : target.value.trim())
let version = 0
let timer: number | undefined

function update(result: ConnectionStatus) {
  if (state.value?.running && !result.running) emit('reset')
  state.value = result
  error.value = result.error || ''
  window.clearTimeout(timer)
  if (result.running) timer = window.setTimeout(refresh, 4000)
}

async function refresh() {
  const id = ++version
  try {
    const result = await connection.status()
    if (id === version) update(result)
  } catch (cause) {
    if (id === version) error.value = errorMessage(cause)
  }
}

async function change(stop: boolean) {
  if (pending.value || props.disabled) return
  const id = ++version
  pending.value = true
  error.value = ''
  emit('reset')
  window.clearTimeout(timer)
  try {
    const result = stop ? await connection.stop(props.role) : await connection.start(server.value
      ? { role: 'server', token: token.value, policy: props.policy, checkpoint: props.checkpoint.trim(),
          device: props.device === 'cuda' ? 'cuda' : 'cpu' }
      : { role: 'host', target: target.value.trim() })
    if (id !== version) return
    update(result)
    if (!stop && result.running && result.role === 'host' && result.url) emit('connected', result.url)
    if (result.running) token.value = ''
  } catch (cause) {
    if (id === version) error.value = errorMessage(cause)
  } finally {
    pending.value = false
  }
}

onMounted(refresh)
onBeforeUnmount(() => {
  ++version
  window.clearTimeout(timer)
})
</script>

<template>
  <div class="connection-controls">
    <div class="path-head">
      <strong>{{ server ? '策略服务' : 'SSH 隧道' }}</strong>
      <button type="button" class="btn ghost" :disabled="pending" @click="refresh">刷新状态</button>
    </div>
    <template v-if="state?.running">
      <p role="status">{{ state.role === 'server' ? '策略服务' : 'SSH 隧道' }}进程运行中 · {{ state.url }}</p>
      <p v-if="state.role !== role" class="note">请切换到正在运行的角色，停止原进程后再启动。</p>
      <template v-else>
        <p class="note">{{ server ? '模型加载可能需要一些时间。请在主机端测试连接，参数修改需重启服务。' : '请填写服务令牌并测试连接。' }}</p>
        <button type="button" class="btn" :disabled="disabled || pending" @click="change(true)">
          {{ server ? '停止策略服务' : '断开隧道' }}
        </button>
      </template>
    </template>
    <template v-else>
      <label v-if="server" class="field">
        <span class="field-label">服务令牌</span>
        <input v-model="token" autocomplete="new-password" type="password" :disabled="pending" placeholder="与主机端使用相同令牌" />
      </label>
      <label v-else class="field">
        <span class="field-label">SSH 目标</span>
        <input v-model="target" :disabled="pending" placeholder="user@GPU_HOST" spellcheck="false" @input="emit('reset')" />
        <span class="field-hint">需预先验证主机指纹并配置免交互 SSH 登录。已有推理地址可跳过此步。</span>
      </label>
      <button type="button" class="btn primary" :disabled="disabled || pending || !canStart" @click="change(false)">
        {{ pending ? '正在启动…' : server ? '一键启动服务' : '一键连接' }}
      </button>
    </template>
    <p v-if="error" role="alert" class="error-text">{{ error }}</p>
  </div>
</template>

<style scoped>
.connection-controls { display: grid; gap: 10px; padding: 14px 0; font-size: 13px; overflow-wrap: anywhere; }
.connection-controls > .btn { justify-self: start; }
.path-head { display: flex; justify-content: space-between; align-items: center; }
</style>
