<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { pairing, type PairingResult, type PairingStatus } from '../api/inference'
import { ApiError } from '../api/client'
import { errorMessage } from '../lib/format'

const props = defineProps<{ server: boolean; target: string; disabled: boolean }>()
const emit = defineEmits<{ joined: [target: string] }>()
const pending = defineModel<boolean>('pending', { required: true })
const opened = ref(false)
const addresses = ref<string[]>([])
const address = ref('')
const username = ref('')
const sshPort = ref(22)
const validPort = computed(() => Number.isInteger(sshPort.value) && sshPort.value > 0 && sshPort.value <= 65535)
const sshTarget = computed(() => {
  const ip = address.value.trim()
  if (!username.value || !validPort.value || !addresses.value.includes(ip)) return ''
  return username.value + '@' + ip + ':' + sshPort.value
})
const status = ref<PairingStatus>()
const result = ref<PairingResult>()
const code = ref('')
const verified = ref(false)
const notice = ref('')
const error = ref('')
const writing = ref(false)
const locked = computed(() => writing.value || pending.value || props.disabled)
let version = 0
let timer: number | undefined
let disposed = false

watch(() => props.target, value => {
  if (value !== result.value?.target) result.value = undefined
})

function update(next: PairingStatus) {
  if (!next.active || status.value?.fingerprint !== next.fingerprint ||
    status.value?.server_fingerprint !== next.server_fingerprint) verified.value = false
  if (!next.active || next.fingerprint) {
    if (code.value) notice.value = ''
    code.value = ''
  }
  if (status.value?.active && !next.active) notice.value = '配对已结束。'
  status.value = next
}

function schedule() {
  window.clearTimeout(timer)
  if (!disposed && opened.value && status.value?.active) timer = window.setTimeout(refresh, 2000)
}

function pairingError(cause: unknown) {
  if (cause instanceof ApiError && [404, 405].includes(cause.status)) {
    return `SSH 配对接口不可用（HTTP ${cause.status}）。请确认两端 Studio 后端已更新至 v1.8.9 或以上，重启后端并刷新网页。使用反向代理时请检查 POST 转发。`
  }
  return errorMessage(cause)
}

async function refresh() {
  const current = ++version
  try {
    const next = await pairing.status()
    if (current !== version) return
    update(next)
    error.value = ''
    return next
  } catch (cause) {
    if (current !== version) return
    status.value = undefined
    verified.value = false
    code.value = ''
    error.value = pairingError(cause)
  } finally {
    if (current === version) schedule()
  }
}

async function toggle(event: Event) {
  opened.value = (event.currentTarget as HTMLDetailsElement).open
  window.clearTimeout(timer)
  verified.value = false
  if (!opened.value) {
    ++version
    if (!props.server) code.value = ''
    return
  }
  if (!props.server || writing.value) return
  status.value = undefined
  const state = await refresh()
  if (disposed || !opened.value || !state) return
  const current = version
  try {
    const data = await pairing.interfaces()
    if (disposed || !opened.value || current !== version) return
    username.value = data.username ?? ''
    addresses.value = data.addresses ?? []
    address.value ||= addresses.value[0] ?? ''
  } catch {
    if (disposed || !opened.value || current !== version) return
    addresses.value = []
    username.value = ''
    // 接口枚举不可用时保留手动填写入口。
    notice.value = '未能列出网卡，请手动填写本机局域网 IP。'
  }
}

async function run(action: 'invite' | 'approve' | 'cancel' | 'join') {
  if (locked.value) return
  if (action === 'invite' && (!validPort.value || !address.value.trim() || status.value?.active)) return
  if (action === 'join' && !code.value.trim()) return
  const fingerprint = status.value?.fingerprint
  if (action === 'approve' && (!verified.value || !fingerprint || !status.value?.active || !status.value.seconds)) return
  ++version
  window.clearTimeout(timer)
  writing.value = true
  pending.value = true
  notice.value = ''
  error.value = ''
  try {
    if (action === 'join') {
      result.value = undefined
      const joined = await pairing.join(code.value.trim())
      if (disposed) return
      result.value = joined
      emit('joined', joined.target)
    } else if (action === 'invite') {
      const { code: invitation, ...next } = await pairing.invite(address.value.trim(), sshPort.value)
      update(next)
      code.value = invitation
    } else if (action === 'approve' && fingerprint) {
      update(await pairing.approve(fingerprint))
      notice.value = '已授权该工作站进行 SSH 转发。请在主机端点击「一键连接」。'
    } else if (action === 'cancel') {
      update(await pairing.cancel())
      notice.value = '已取消配对。'
    }
  } catch (cause) {
    error.value = pairingError(cause)
    if (props.server) status.value = undefined
    notice.value = ''
    code.value = ''
  } finally {
    verified.value = false
    if (action === 'join') code.value = ''
    writing.value = false
    if (!disposed) pending.value = false
    schedule()
  }
}

async function copyTarget() {
  try {
    await navigator.clipboard.writeText(sshTarget.value)
    notice.value = '已复制 SSH 目标，请粘贴到主机端。'
  } catch {
    notice.value = '请手动选中并复制上方 SSH 目标。'
  }
}

async function copyCode() {
  try {
    await navigator.clipboard.writeText(code.value)
    notice.value = '已复制配对码。'
  } catch {
    notice.value = '请手动选择并复制配对码。'
  }
}

onBeforeUnmount(() => {
  disposed = true
  ++version
  window.clearTimeout(timer)
})
</script>

<template>
  <details class="ssh-setup" @toggle="toggle">
    <summary>SSH 配对 · {{ server ? '授权工作站' : '连接 GPU 电脑' }}</summary>
    <div v-if="opened" class="pair-body" :aria-busy="writing">
      <template v-if="server">
        <p>生成配对码后，所选网卡将在 TCP 8767 端口监听 180 秒。仅在可信局域网使用。</p>
        <template v-if="!status">
          <button type="button" class="btn" :disabled="locked" @click="refresh">刷新配对状态</button>
        </template>
        <template v-else-if="!status.active">
          <label class="field">
            <span class="field-label">本机局域网 IP</span>
            <input v-model="address" list="pairing-ips" :disabled="locked" autocomplete="off" spellcheck="false" />
          </label>
          <datalist id="pairing-ips">
            <option v-for="ip in addresses" :key="ip" :value="ip" />
          </datalist>
          <label class="field">
            <span class="field-label">SSH 登录端口</span>
            <input v-model.number="sshPort" type="number" min="1" max="65535" :disabled="locked" />
          </label>
          <p v-if="addresses.length > 1">检测到多个地址，请选择主机端能访问的网卡 IP。</p>
          <template v-if="sshTarget">
            <p>SSH 目标（当前 Studio 账号） <code>{{ sshTarget }}</code></p>
            <button type="button" class="btn" :disabled="locked" @click="copyTarget">复制 SSH 目标</button>
          </template>
          <p v-else>在 GPU 电脑终端用 <code>whoami</code> 查看登录账号，用 <code>hostname -I</code> 查看本机 IP。首次配对请用普通账号运行 Studio。</p>
          <button type="button" class="btn" :disabled="locked || !address.trim() || !validPort" @click="run('invite')">生成配对码</button>
        </template>
        <template v-else>
          <p>剩余 {{ status.seconds }} 秒。收起此处不会取消配对。</p>
          <template v-if="code">
            <p>仅经可信渠道把临时配对码交给主机端操作者。</p>
            <textarea aria-label="临时配对码" rows="2" :value="code" readonly spellcheck="false" />
            <button class="btn" type="button" :disabled="locked" @click="copyCode">复制配对码</button>
          </template>
          <p v-else-if="!status.fingerprint">正在等待工作站申请。配对码不保存，遗失后请取消并重新生成。</p>
          <p>服务器指纹 <span class="mono">{{ status.server_fingerprint }}</span></p>
          <template v-if="status.fingerprint">
            <p>工作站指纹 <span class="mono">{{ status.fingerprint }}</span></p>
            <p>授权后将在本机 SSH 授权列表中登记工作站公钥。配对码过期不会撤销已授予的转发权限。</p>
            <label class="check-row">
              <input v-model="verified" type="checkbox" :disabled="locked" />
              已与主机端核对双方指纹，允许该工作站通过 SSH 转发推理服务
            </label>
            <button type="button" class="btn primary" :disabled="locked || !verified || !status.seconds" @click="run('approve')">授权工作站</button>
          </template>
          <button class="btn" type="button" :disabled="locked" @click="run('cancel')">取消配对</button>
        </template>
      </template>
      <template v-else>
        <p>请从可信的服务器操作者获取临时配对码。请勿输入密码、私钥或服务令牌。</p>
        <textarea aria-label="服务器配对码" v-model="code" rows="2" :disabled="locked"
          autocomplete="off" spellcheck="false" @input="result = undefined" />
        <button type="button" class="btn" :disabled="locked || !code.trim()" @click="run('join')">申请配对</button>
        <template v-if="result">
          <p>服务器指纹 <span class="mono">{{ result.server_fingerprint }}</span></p>
          <p>工作站指纹 <span class="mono">{{ result.fingerprint }}</span></p>
          <p>已填入目标 {{ result.target }}。请与服务器端核对双方指纹，待对方授权后点击「一键连接」。</p>
        </template>
      </template>
      <p v-if="writing" role="status">正在处理配对请求…</p>
      <p v-if="notice" role="status">{{ notice }}</p>
      <p v-if="error" class="error-text" role="alert">{{ error }}</p>
    </div>
  </details>
</template>

<style scoped>
.ssh-setup { padding: 10px 12px; background: var(--bone); border-radius: var(--radius-sm); line-height: 1.6; }
summary { cursor: pointer; color: var(--clay); }
.pair-body { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; padding-top: 10px; }
.pair-body p { margin: 0; }
.pair-body code { user-select: all; }
.pair-body button { justify-self: start; }
.pair-body textarea { width: 100%; min-width: 0; resize: vertical; font: 12px/1.5 var(--font-mono); }
</style>
