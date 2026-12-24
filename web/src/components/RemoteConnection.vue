<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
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
const target = ref('')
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
const setup = computed(() => {
  if (props.role === 'server') return [{ label: '登记公钥', command: 'bash scripts/ssh-setup.sh server' }]
  if (!validTarget.value || !validForward.value) return []
  const args = '-t ' + destination.value + ' -L ' + listen.value + ':' + props.port
  return [
    { label: '首次配置', command: 'bash scripts/ssh-setup.sh host ' + args },
    { label: '验证隧道', command: 'bash scripts/ssh-setup.sh verify ' + args },
  ]
})
const copyStatus = ref('')
async function copy(label: string, command: string) {
  try {
    await navigator.clipboard.writeText(command)
    copyStatus.value = label + '命令已复制'
  } catch {
    copyStatus.value = '请手动选择并复制命令'
  }
}
function resetTarget() {
  copyStatus.value = ''
  emit('reset')
}
const token = ref('')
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
        <p class="note">{{ server ? '模型加载可能需要一些时间。请在主机端测试连接，参数修改需重启服务。' : '在远程推理页填写服务令牌，再到「推理确认」测试连接。' }}</p>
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
      <template v-else>
        <div class="ssh-fields">
          <label class="field">
            <span class="field-label">SSH 目标</span>
            <input v-model="target" :disabled="pending" maxlength="255" placeholder="user@gpu:2222 或 SSH 别名"
              autocomplete="off" spellcheck="false" @input="resetTarget" />
          </label>
          <label class="field">
            <span class="field-label">本地转发端口</span>
            <input v-model="localPort" :disabled="pending" :placeholder="String(port)" inputmode="numeric"
              autocomplete="off" @input="resetTarget" />
          </label>
        </div>
        <p v-if="destination && !validTarget" class="error-text">请填写 SSH 别名或 user@host，可附加 :端口（1–65535）。</p>
        <p v-if="!validForward" class="error-text">本地转发端口应为 1–65535 的整数。</p>
        <p v-else class="note">本机 127.0.0.1:{{ listen }} → GPU 电脑 127.0.0.1:{{ port }}</p>
      </template>
      <FieldHelp v-if="server" title="如何生成服务令牌？">
        <p>在服务器终端运行下方命令，复制输出的随机字符串填入上方。通过安全渠道交给主机端，双方使用同一串字符。</p>
        <code>python -c "import secrets; print(secrets.token_urlsafe(32))"</code>
        <p>服务令牌不会保存。遗失后请生成新令牌并重新启动策略服务。</p>
      </FieldHelp>
      <FieldHelp v-else title="如何获取 SSH 目标？">
        <p>使用服务器的 SSH 登录账号和主机端可访问的地址，例如 <code>robot@192.168.1.20</code>。已配置 SSH 别名时也可直接填别名。</p>
        <p>在 Linux 服务器上用 <code>whoami</code> 查看当前账号，用 <code>hostname -I</code> 查看 IP。多网卡时，选择主机端能访问的 IP。</p>
        <p>首次使用请展开下方 SSH 配置。SSH 登录端口与推理端口相互独立。已有可用推理地址时可跳过 SSH。</p>
      </FieldHelp>
      <details class="ssh-setup">
        <summary>{{ server ? 'SSH 配置 · 登记工作站公钥' : 'SSH 配置 · 首次连接与验收' }}</summary>
        <p v-if="server">在 GPU 电脑的项目根目录运行命令。粘贴工作站公钥，核对指纹后再授权登录。切勿输入私钥或服务令牌。</p>
        <p v-else>在运行工作台的主机项目根目录执行首次配置。与服务器管理员核对主机指纹，按需在服务器端登记公钥。验收只检查 SSH 和端口，验证通过后点「一键连接」。</p>
        <p v-if="!setup.length" class="note">填写有效的 SSH 目标和端口后生成配置命令。</p>
        <div v-for="step in setup" :key="step.label" class="ssh-step">
          <code>{{ step.command }}</code>
          <button type="button" class="btn" @click="copy(step.label, step.command)">复制{{ step.label }}命令</button>
        </div>
        <span role="status">{{ copyStatus }}</span>
      </details>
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
.ssh-fields, .ssh-step { display: grid; grid-template-columns: minmax(0, 1fr) minmax(140px, 28%); gap: 12px; align-items: end; }
.ssh-setup { padding: 10px 12px; background: var(--bone); border-radius: var(--radius-sm); line-height: 1.6; }
.ssh-setup summary { cursor: pointer; color: var(--clay); }
.ssh-setup code { user-select: all; font: 12px/1.6 var(--font-mono); }
.ssh-step { align-items: center; margin-top: 8px; }
.ssh-step .btn { justify-self: end; font-size: 12px; min-height: 32px; }
@container main (max-width: 740px) {
  .ssh-fields, .ssh-step { grid-template-columns: minmax(0, 1fr); }
  .ssh-step .btn { justify-self: start; }
}
</style>
