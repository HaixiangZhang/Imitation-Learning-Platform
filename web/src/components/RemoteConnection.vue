<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import SshPairing from './SshPairing.vue'
import FieldHelp from './FieldHelp.vue'
import { connection, type ConnectionRole, type ConnectionStatus } from '../api/inference'
import { errorMessage } from '../lib/format'

const props = defineProps<{
  port: number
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
const pairedKey = 'ilbench.pairedSshTarget'
const target = ref('')
if (props.role === 'host') {
  try { target.value = localStorage.getItem(pairedKey) || '' } catch { /* 允许禁用本地存储 */ }
}
const localPort = defineModel<string>('localPort', { required: true })
const destination = computed(() => target.value.trim())
const listen = computed(() => localPort.value ? Number(localPort.value) : props.port)
const validTarget = computed(() => {
  const host = destination.value
  const match = /^(?:[\w.][\w.-]*@)?\w[\w.-]*(?::([0-9]{1,5}))?$/.exec(host)
  return host.length <= 255 && !!match && (!match[1] || validPort(match[1]))
})
function validPort(value: string) {
  return /^[0-9]{1,5}$/.test(value) && Number(value) >= 1 && Number(value) <= 65535
}
const validForward = computed(() => !localPort.value || validPort(localPort.value))
function applyTarget(value: string) {
  target.value = value
  try { localStorage.setItem(pairedKey, value) } catch { /* 仅保留本次配对目标 */ }
  emit('reset')
}
const changing = ref(false)
const token = ref('')
const tokenNotice = ref('')
function generateToken() {
  token.value = Array.from(crypto.getRandomValues(new Uint8Array(32)), byte => byte.toString(16).padStart(2, '0')).join('')
  tokenNotice.value = '令牌已生成，请在启动前复制给主机端。'
}
async function copyToken() {
  try {
    await navigator.clipboard.writeText(token.value)
    tokenNotice.value = '令牌已复制，请通过可信渠道传递。'
  } catch {
    tokenNotice.value = '无法访问剪贴板，请允许本机网页复制。'
  }
}
const state = ref<ConnectionStatus>()
const error = ref('')
const server = computed(() => props.role === 'server')
const canStart = computed(() => server.value
  ? props.policy && props.checkpoint.trim() && token.value && ['cpu', 'cuda'].includes(props.device)
  : validTarget.value && validForward.value)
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
  if (pending.value || props.disabled || (!stop && !canStart.value)) return
  const id = ++version
  changing.value = true
  pending.value = true
  error.value = ''
  emit('reset')
  window.clearTimeout(timer)
  try {
    const result = stop ? await connection.stop(props.role) : await connection.start(server.value
      ? { role: 'server', token: token.value, policy: props.policy, checkpoint: props.checkpoint.trim(),
          device: props.device === 'cuda' ? 'cuda' : 'cpu' }
      : { role: 'host', target: destination.value, local_port: localPort.value ? listen.value : undefined })
    if (id !== version) return
    update(result)
    if (!stop && result.running && result.role === 'host' && result.url) emit('connected', result.url)
    if (result.running) {
      token.value = ''
      tokenNotice.value = ''
    }
  } catch (cause) {
    if (id === version) error.value = errorMessage(cause)
  } finally {
    changing.value = false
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
        <p class="note">{{ server ? '模型加载可能需要一些时间。请在主机端测试连接，参数修改需重启服务。' : '在远程推理页填写服务令牌，再到「推理确认」测试连接。' }}</p>
        <button type="button" class="btn" :disabled="disabled || pending" @click="change(true)">
          {{ server ? '停止策略服务' : '断开隧道' }}
        </button>
      </template>
    </template>
    <template v-else>
      <label v-if="server" class="field">
        <span class="field-label">服务令牌</span>
        <input v-model="token" @input="tokenNotice = ''" autocomplete="new-password" type="password" :disabled="pending" placeholder="与主机端使用相同令牌" />
      </label>
      <template v-else>
        <div class="ssh-fields">
          <label class="field">
            <span class="field-label">SSH 目标</span>
            <input v-model="target" :disabled="pending" maxlength="255" placeholder="user@gpu:2222 或 SSH 别名"
              autocomplete="off" spellcheck="false" @input="emit('reset')" />
          </label>
          <label class="field">
            <span class="field-label">本地转发端口</span>
            <input v-model="localPort" :disabled="pending" :placeholder="String(port)" inputmode="numeric"
              autocomplete="off" @input="emit('reset')" />
          </label>
        </div>
        <p v-if="destination && !validTarget" class="error-text">请填写 SSH 别名或 user@host，可附加 :端口（1–65535）。</p>
        <p v-if="!validForward" class="error-text">本地转发端口应为 1–65535 的整数。</p>
        <p v-else class="note">本机 127.0.0.1:{{ listen }} → GPU 电脑 127.0.0.1:{{ port }}</p>
      </template>
      <div v-if="server">
        <button type="button" class="btn" :disabled="pending || !!token" @click="generateToken">生成令牌</button>
        <button type="button" class="btn ghost" :disabled="pending || !token" @click="copyToken">复制令牌</button>
        <p v-if="tokenNotice" class="note" role="status">{{ tokenNotice }}</p>
      </div>
      <FieldHelp v-if="server" title="如何生成服务令牌？">
        <p>清空输入框后点击「生成令牌」，浏览器会在本机生成随机令牌。启动前请先复制，通过可信渠道交给主机端。配对码与服务令牌分别使用。</p>
        <p>服务令牌不会保存。遗失后请生成新令牌并重新启动策略服务。</p>
      </FieldHelp>
      <FieldHelp v-else title="如何获取 SSH 目标？">
        <p>使用服务器的 SSH 登录账号和主机端可访问的地址，例如 <code>robot@192.168.1.20</code>。已配置 SSH 别名时也可直接填别名。</p>
        <p>请服务器操作者确认账号和局域网 IP。使用下方配对功能时，工作台会自动填入目标。</p>
        <p>首次使用请展开下方 SSH 配对。SSH 登录端口与推理端口相互独立。已有可用推理地址时可跳过 SSH。</p>
      </FieldHelp>
      <button type="button" class="btn primary" :disabled="disabled || pending || !canStart" @click="change(false)">
        {{ changing ? '正在启动…' : server ? '一键启动服务' : '一键连接' }}
      </button>
    </template>
    <SshPairing v-model:pending="pending" :server="server" :target="target"
      :disabled="disabled || (!server && !!state?.running)" @joined="applyTarget" />
    <p v-if="error" role="alert" class="error-text">{{ error }}</p>
  </div>
</template>

<style scoped>
.connection-controls { display: grid; gap: 10px; padding: 14px 0; font-size: 13px; overflow-wrap: anywhere; }
.connection-controls > .btn { justify-self: start; }
.path-head { display: flex; justify-content: space-between; align-items: center; }
.ssh-fields { display: grid; grid-template-columns: minmax(0, 1fr) minmax(140px, 28%); gap: 12px; align-items: end; }
@container main (max-width: 740px) {
  .ssh-fields { grid-template-columns: minmax(0, 1fr); }
}
</style>
