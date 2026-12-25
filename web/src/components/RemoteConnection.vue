<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useToast } from '../composables/useToast'
import SshPairing from './SshPairing.vue'
import FieldHelp from './FieldHelp.vue'
import { connection, pairing, type ConnectionRole, type ConnectionStatus } from '../api/inference'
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
const invalidIp = computed(() => {
  const host = destination.value.split('@').pop()?.split(':')[0] ?? ''
  if (!host.includes('.') || !/^[0-9.]+$/.test(host)) return false
  const parts = host.split('.')
  return parts.length !== 4 || parts.some(part => !/^(0|[1-9]\d{0,2})$/.test(part) || Number(part) > 255)
})
const validTarget = computed(() => {
  const host = destination.value
  const match = /^(?:[\w.][\w.-]*@)?\w[\w.-]*(?::([0-9]{1,5}))?$/.exec(host)
  return !invalidIp.value && host.length <= 255 && !!match && (!match[1] || validPort(match[1]))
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
const sshAddress = ref('')
const addressNotice = ref('')
const readingAddress = ref(false)

async function showAddress() {
  if (readingAddress.value) return
  readingAddress.value = true
  sshAddress.value = addressNotice.value = ''
  try {
    const { username, tailscale_ip } = await pairing.interfaces()
    if (!username) addressNotice.value = '请使用普通 SSH 登录账号运行服务器端 Studio。'
    else if (tailscale_ip) sshAddress.value = username + '@' + tailscale_ip
    else addressNotice.value = '未检测到 Tailscale 网卡。请在 GPU 电脑运行 tailscale ip -4 核对地址，或在下方「SSH 配对」选择局域网 IP。'
  } catch (cause) {
    addressNotice.value = '读取 SSH 地址失败。' + errorMessage(cause)
  } finally {
    readingAddress.value = false
  }
}

async function copyAddress() {
  try {
    await navigator.clipboard.writeText(sshAddress.value)
    addressNotice.value = '已复制，请粘贴到主机端的「SSH 目标」。'
  } catch {
    addressNotice.value = '请手动选中并复制上方地址。'
  }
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

const toast = useToast()
let awaitingStart = false
let successToast: number | undefined
function clearSuccess() {
  if (successToast !== undefined) toast.remove(successToast)
  successToast = undefined
}
const successMessage = computed(() => state.value?.role === 'server'
  ? '策略服务启动成功，模型已加载'
  : 'SSH 隧道连接成功')
const ready = computed(() => state.value?.running && state.value.ready === true && !error.value)

function update(result: ConnectionStatus) {
  if (state.value?.running && !result.running) emit('reset')
  state.value = result
  error.value = result.error || ''
  window.clearTimeout(timer)
  if (!result.running) awaitingStart = false
  if (!ready.value) clearSuccess()
  if (awaitingStart && ready.value && result.role === props.role) {
    awaitingStart = false
    successToast = toast.push('ok', successMessage.value)
  }
  if (result.running) timer = window.setTimeout(refresh, result.ready === false ? 1200 : 4000)
}

async function refresh() {
  const id = ++version
  window.clearTimeout(timer)
  try {
    const result = await connection.status()
    if (id === version) update(result)
  } catch (cause) {
    if (id !== version) return
    clearSuccess()
    error.value = errorMessage(cause)
    if (state.value?.running) timer = window.setTimeout(refresh, 4000)
  }
}

async function change(stop: boolean) {
  if (pending.value || props.disabled || (!stop && !canStart.value)) return
  const id = ++version
  clearSuccess()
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
    awaitingStart = !stop
    update(result)
    if (!stop && result.running && result.role === 'host' && result.url) emit('connected', result.url)
    if (result.running) {
      token.value = ''
      tokenNotice.value = ''
    }
  } catch (cause) {
    if (id === version) {
      error.value = errorMessage(cause)
      if (state.value?.running) timer = window.setTimeout(refresh, 4000)
    }
  } finally {
    changing.value = false
    pending.value = false
  }
}

onMounted(refresh)
onBeforeUnmount(() => {
  clearSuccess()
  ++version
  window.clearTimeout(timer)
})
</script>

<template>
  <div class="connection-controls">
    <div class="path-head">
      <strong>{{ server ? '策略服务' : 'SSH 隧道' }}</strong>
      <div class="address-actions">
        <button v-if="server" type="button" class="btn" :disabled="readingAddress" @click="showAddress">
          {{ readingAddress ? '正在读取…' : sshAddress ? '刷新 SSH 地址' : '显示 SSH 地址' }}
        </button>
        <button type="button" class="btn ghost" :disabled="pending" @click="refresh">刷新状态</button>
      </div>
    </div>
    <div v-if="server && (sshAddress || addressNotice)" class="connection-state" role="status">
      <template v-if="sshAddress">
        <span>Tailscale · <code>{{ sshAddress }}</code></span>
        <button type="button" class="btn" @click="copyAddress">复制地址</button>
      </template>
      <p v-if="addressNotice" class="note">{{ addressNotice }}</p>
    </div>
    <template v-if="state?.running">
      <div class="connection-state" :class="{ ready }" role="status" aria-live="polite">
        <strong v-if="changing">正在停止…</strong>
        <strong v-else-if="error">暂时无法确认连接状态</strong>
        <strong v-else-if="ready">✓ {{ successMessage }}</strong>
        <strong v-else-if="state.ready === false">{{ state.role === 'server' ? '正在加载模型，等待策略服务响应…' : '正在建立 SSH 隧道…' }}</strong>
        <strong v-else>进程运行中，尚未确认就绪</strong>
        <span class="mono">{{ state.url }}</span>
      </div>
      <p v-if="state.role !== role" class="note">请切换到正在运行的角色，停止原进程后再启动。</p>
      <template v-else>
        <p v-if="!error && !changing && state.ready !== false" class="note">{{ server ? '请在主机端连接 SSH 隧道，并使用相同令牌测试连接。' : '请在「远程推理」填写访问令牌，再到「推理确认」测试服务连通性。' }}</p>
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
        <p v-if="invalidIp" class="error-text">请填完整的服务器 IPv4 地址，例如 robot@192.168.1.20。</p>
        <p v-else-if="destination && !validTarget" class="error-text">请填写 SSH 别名或 user@host，可附加 :端口（1–65535）。</p>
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
        <p><strong>自动获取</strong>　两端在同一 Tailscale 网络时，在 GPU 电脑选择「服务器端 → 显示 SSH 地址 → 复制地址」。使用局域网或自定义端口时，展开「SSH 配对」核对网卡和端口后复制目标。已有密钥登录时直接粘贴到上方。首次使用可通过配对码自动填入。</p>
        <p><strong>手动查询</strong>　在 GPU 电脑的 Linux 终端运行以下命令。</p>
        <p><code>whoami</code>　查看 SSH 登录用户名。</p>
        <p><code>hostname -I</code>　列出本机 IP。若有多个地址，用 <code>ip -br -4 addr</code> 查看网卡，选择主机端能访问的局域网 IPv4，去掉末尾的 /24 等前缀长度。</p>
        <p>例如用户名为 robot，IP 为 192.168.1.20，填写 <code>robot@192.168.1.20</code>。SSH 默认端口为 22，若改为 2222，填写 <code>robot@192.168.1.20:2222</code>。右侧本地转发端口单独填写。已有 SSH 别名也可直接使用。</p>
      </FieldHelp>
      <button type="button" class="btn primary" :disabled="disabled || pending || !canStart" @click="change(false)">
        {{ changing ? (server ? '正在启动…' : '正在连接…') : server ? '一键启动服务' : '一键连接' }}
      </button>
    </template>
    <SshPairing v-model:pending="pending" :server="server" :target="target"
      :disabled="disabled || (!server && !!state?.running)" @joined="applyTarget" />
    <p v-if="error" role="alert" class="error-text">{{ error }}</p>
  </div>
</template>

<style scoped>
.connection-controls { display: grid; gap: 10px; padding: 14px 0; font-size: 13px; overflow-wrap: anywhere; }
.connection-state { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px 12px; padding: 12px; border-radius: var(--radius-sm); background: var(--bone); }
.connection-state.ready { background: var(--sage-soft); color: var(--sage); }
.connection-state .mono { font-size: 12px; }
.connection-controls > .btn { justify-self: start; }
.address-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.connection-state code { user-select: all; font: 14px var(--font-mono); }
.connection-state p { flex-basis: 100%; margin: 0; }
.path-head { display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between; align-items: center; }
.ssh-fields { display: grid; grid-template-columns: minmax(0, 1fr) minmax(140px, 28%); gap: 12px; align-items: end; }
@container main (max-width: 740px) {
  .ssh-fields { grid-template-columns: minmax(0, 1fr); }
}
</style>
