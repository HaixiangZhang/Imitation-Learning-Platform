<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'

import RemoteConnection from '../components/RemoteConnection.vue'
import { pingRemoteInference, predictRemote, type ConnectionRole } from '../api/inference'
import { api } from '../api/client'
import { scanCheckpoints } from '../api/models'
import FieldHelp from '../components/FieldHelp.vue'
import PageSection from '../components/PageSection.vue'
import DatasetFields, { datasetFields } from '../components/DatasetFields.vue'
import RecordHistoryInput from '../components/RecordHistoryInput.vue'
import CameraStream from '../components/CameraStream.vue'
import CameraTestDialog from '../components/CameraTestDialog.vue'
import ConfigForm from '../components/ConfigForm.vue'
import PolicySelect from '../components/PolicySelect.vue'
import PageHeader from '../components/PageHeader.vue'
import SubNav from '../components/SubNav.vue'
import { subCollapsed, type SubNavItem } from '../lib/subnav'
import { useExperiment } from '../composables/useExperiment'
import { errorMessage } from '../lib/format'
import { getByPath, useConfigForm, type FieldSpec } from '../lib/config'

type Mode = 'local' | 'remote'

const localFields: FieldSpec[] = [
  ...datasetFields,
  {
    key: 'inference.checkpoint', blank: true,
    label: 'Checkpoint 路径',
  },
  { key: 'inference.device', label: '设备', type: 'select', options: ['cpu', 'cuda'] },
  { key: 'inference.max_steps', label: '最大测试帧数', type: 'number' },
  {
    key: 'inference.split',
    label: '测试划分',
    type: 'select',
    options: ['test', 'val', 'train'],
  },
]

const remoteFields: FieldSpec[] = [
  {
    key: 'remote.url', blank: true,
    label: '远端推理地址',
  },
  { key: 'remote.token', blank: true, label: '访问令牌', placeholder: '内置策略服务必填' },
  { key: 'remote.timeout_s', label: '请求超时（秒）', type: 'number' },
  { key: 'inference.max_steps', label: '最大测试帧数', type: 'number' },
]

const mode = ref<Mode>('local')
const role = ref<ConnectionRole>('host')
const server = computed(() => mode.value === 'remote' && role.value === 'server')
const connecting = ref(false)
const { studio, busy, message, validate, launch } = useExperiment('inference')
const config = computed(() => studio.config)
const dataset = ref<InstanceType<typeof DatasetFields>>()
const ready = computed(() => !studio.loading && studio.policies.length > 0)
const port = computed(() => {
  const value = Number(getByPath(config.value, 'remote.server.port'))
  return Number.isInteger(value) && value > 0 && value <= 65535 ? value : 9000
})
const localPort = ref('')
const forwardedPort = computed(() => {
  const value = Number(localPort.value)
  return /^[0-9]{1,5}$/.test(localPort.value) && value > 0 && value <= 65535 ? value : port.value
})
const tunnel = computed(() => `http://127.0.0.1:${forwardedPort.value}/predict`)

// useConfigForm 切换策略时重置参数。保留用户已选的数据集及其划分，不跨策略复用权重。
let previous: Record<string, unknown> = {}
watch(config, (_, before) => {
  if (before.dataset) previous = Object.fromEntries(datasetFields.map(({ key }) => [key, local.values[key]]))
})
const local = useConfigForm(localFields, config)
const remote = useConfigForm(remoteFields, config)

type History = { root?: string; repo_id?: string; split_file?: string; checkpoints?: Record<string, string>; urls?: string[]; url?: string }
const history = ref<History>({})
const saving = ref(false)
const loaded = ref(false)
const candidates = ref<string[]>([])
const checkpointField = ref<InstanceType<typeof RecordHistoryInput>>()
const checkpointLabels = ref(new Map<string, string>())
const scanNotice = ref('')
const scanned = ref(false)
// Older Studio scans and saved paths may contain a resume file instead of its inference directory.
function inferencePath(path: string) {
  return studio.selectedPolicy && studio.selectedPolicy !== 'bc'
    ? path.replace(/((?:^|\/)pretrained_model)\/train_config\.json\s*$/, '$1')
    : path
}

watch(() => local.values['inference.checkpoint'], path => {
  if (typeof path === 'string') local.values['inference.checkpoint'] = inferencePath(path)
})

const checkpoints = computed(() => {
  const saved = history.value.checkpoints?.[studio.selectedPolicy]
  const paths = [...candidates.value]
  if (saved && !(scanned.value && saved.includes('/checkpoints/last/'))) paths.push(inferencePath(saved))
  return [...new Set(paths)]
})
const scanning = ref(false)
let scanId = 0

function restore(data: { paths: string[]; entries?: Record<string, { settings: object }>; inference?: History }) {
  if (loaded.value) return
  loaded.value = true
  history.value = data.inference ?? {}
  const saved = history.value.root
  const root = saved ?? (history.value.repo_id ? undefined
    : data.paths?.find(path => Object.keys(data.entries?.[path]?.settings ?? {}).length))
  if (!local.values['dataset.root'] && !local.values['dataset.repo_id']) {
    if (root && data.entries?.[root]) dataset.value?.select(root)
    else if (saved !== undefined) {
      local.values['dataset.root'] = saved
      local.values['dataset.repo_id'] = history.value.repo_id ?? ''
      local.values['dataset.split_file'] = history.value.split_file ?? ''
      if (saved) message.value = '已恢复手填路径，当前没有有效检查记录。'
    }
  }
  local.values['inference.checkpoint'] ||= history.value.checkpoints?.[studio.selectedPolicy] ?? ''
  remote.values['remote.url'] ||= history.value.url ?? ''
}

watch([config, () => studio.selectedPolicy], () => {
  Object.assign(local.values, previous)
  previous = {}
  local.values['inference.checkpoint'] = history.value.checkpoints?.[studio.selectedPolicy] ?? ''
  if (!remote.values['remote.url']) remote.values['remote.url'] = history.value.url ?? ''
  candidates.value = []
  scanned.value = false
  checkpointLabels.value.clear()
  scanNotice.value = ''
  ++scanId
  scanning.value = false
})

async function scan() {
  const id = ++scanId
  scanning.value = true
  message.value = ''
  try {
    const result = await scanCheckpoints(studio.selectedPolicy, 'inference')
    if (id !== scanId) return
    scanned.value = true
    const items = result.candidates ?? []
    const valid = items.filter(item => item.status === 'ok')
    candidates.value = valid.map(item => inferencePath(item.path))
    checkpointLabels.value = new Map(valid.flatMap(item => item.latest ? [[inferencePath(item.path), item.latest] as const] : []))
    const missing = result.unavailable_last?.[0]
    scanNotice.value = ''
    if (!valid.length) {
      const detail = items.find(item => item.path.includes('/checkpoints/last/'))?.detail || items[0]?.detail
      scanNotice.value = missing ? `${missing} 没有可用的推理权重。请核对策略、链接目标和权重完整性。` : '未找到可用权重。'
      if (detail) scanNotice.value += detail
    } else {
      await nextTick()
      if (id === scanId) checkpointField.value?.openOptions()
    }
  } catch (cause) {
    if (id === scanId) message.value = errorMessage(cause)
  } finally {
    if (id === scanId) scanning.value = false
  }
}

async function savePaths() {
  const url = String(remote.values['remote.url'] ?? '').trim()
  const root = String(local.values['dataset.root'] ?? '').trim()
  const policy = studio.selectedPolicy
  const checkpoint = String(local.values['inference.checkpoint'] ?? '').trim()
  const isRemote = mode.value === 'remote'
  saving.value = true
  try {
    if (isRemote) {
      const parsed = new URL(url)
      if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password || parsed.search || parsed.hash)
        throw new Error('请仅保存 HTTP(S) 服务地址，凭据请单独填写。')
      await api.post('/dataset/inference', { url }, { silent: true })
      history.value.urls = [...new Set([url, ...(history.value.urls ?? [])])]
      history.value.url = url
    } else {
      await api.post('/dataset/inference', {
        root, policy, checkpoint, repo_id: local.values['dataset.repo_id'], split_file: local.values['dataset.split_file'],
      }, { silent: true })
      history.value.checkpoints = { ...history.value.checkpoints, [policy]: checkpoint }
      history.value.root = root
      dataset.value?.remember()
    }
    message.value = isRemote ? '已保存地址，令牌不会保存。' : '已保存本地路径。'
  } catch (cause) {
    message.value = '保存失败：' + errorMessage(cause)
  } finally {
    saving.value = false
  }
}

const stream = ref<InstanceType<typeof CameraStream> | null>(null)
const cameraTestOpen = ref(false)

const pinging = ref(false)
const predicting = ref(false)
const pingText = ref('')
const predictText = ref('')
const remoteError = ref('')
const authRejected = ref(false)
const tokenField = ref<HTMLElement>()

function rejectAuth(sentToken: boolean) {
  authRejected.value = true
  confirmSafety.value = false
  pingText.value = ''
  predictText.value = ''
  remoteError.value = sentToken
    ? 'HTTP 401 · 服务拒绝了访问令牌。请核对目标服务器和本次启动使用的服务令牌，再测试连接。'
    : 'HTTP 401 · 主机端未填写访问令牌。请先连接隧道，再填入服务器本次启动使用的服务令牌。'
}

async function editAccessToken() {
  section.value = '远程推理'
  await nextTick()
  tokenField.value?.querySelector('input')?.focus()
}

const liveLocal = ref(false)
const deviceMode = computed(() => !server.value && (mode.value === 'remote' || liveLocal.value))
const locked = computed(() => busy.value || saving.value || pinging.value || predicting.value || connecting.value || cameraTestOpen.value)
function resetConnection() {
  authRejected.value = false
  executeArm.value = false
  confirmSafety.value = false
  remote.values['remote.token'] = ''
  pingText.value = ''
  predictText.value = ''
  remoteError.value = ''
}
function switchRole(next: ConnectionRole) {
  if (locked.value || role.value === next) return
  stream.value?.stopAll()
  resetConnection()
  message.value = ''
  role.value = next
}
const visibleLocalFields = computed(() => localFields.filter(f =>
  !f.key.startsWith('dataset.') && f.key !== 'inference.checkpoint' && (!liveLocal.value || f.key !== 'inference.split')))
const asyncEnabled = ref(false)
const chunkSize = ref<number | string>('')
const controlHz = ref<number | string>('')
const asyncAvailable = computed(() => typeof config.value.remote?.async_enabled === 'boolean')
watch(config, value => {
  asyncEnabled.value = value.remote?.async_enabled === true
  chunkSize.value = value.remote?.chunk_size ?? ''
  controlHz.value = value.remote?.control_hz ?? ''
}, { immediate: true })

const sequenceError = computed(() => {
  if (!asyncEnabled.value) return ''
  const count = Number(chunkSize.value)
  const hz = Number(controlHz.value)
  if (!Number.isInteger(count) || count < 2 || count > 50) return '每组动作数须为 2 至 50 的整数。'
  if (!Number.isInteger(hz) || hz < 1 || hz > 50) return '主机控制频率须为 1 至 50 的整数。'
  return ''
})

const lowBandwidth = ref(false)
const executeArm = ref(false)
watch(lowBandwidth, () => {
  predictText.value = ''
  confirmSafety.value = false
})
const confirmSafety = ref(false)
watch([mode, liveLocal, () => studio.selectedPolicy], () => { executeArm.value = false })
watch([mode, liveLocal, executeArm, asyncEnabled, chunkSize, controlHz, () => studio.selectedPolicy, local.values, remote.values], () => {
  confirmSafety.value = false
})
watch(() => remote.values['remote.url'], () => {
  remote.values['remote.token'] = ''
})
watch([() => remote.values['remote.url'], () => remote.values['remote.token']], () => {
  authRejected.value = false
  pingText.value = ''
  predictText.value = ''
  remoteError.value = ''
})

const isRealRobot = computed(() => executeArm.value && confirmSafety.value)

const inferenceSummary = computed(() => {
  const policy = studio.selectedPolicy?.toUpperCase()
  if (server.value) return [policy, '服务器端'].filter(Boolean).join(' · ')
  if (!deviceMode.value) return ['离线回放', policy].filter(Boolean).join(' · ')
  const execution = isRealRobot.value ? '真机执行' : executeArm.value ? '待安全确认' : '只读'
  return [execution, mode.value === 'remote' ? '主机端' : policy].filter(Boolean).join(' · ')
})

const description = computed(() =>
  mode.value === 'local'
    ? '使用本机模型回放数据集，或接入从臂和相机，先只读演练再执行。'
    : server.value ? '加载本机模型，接收主机端的观测并返回预测动作。服务器端不连接机械臂或相机。'
    : '把观测发到远端推理服务，先验证连通性，再决定是否把动作下发给从臂。',
)

const cameraDevices = computed(() => {
  const devices = getByPath(studio.config, 'camera.devices')
  if (Array.isArray(devices)) return devices
  if (devices && typeof devices === 'object') return Object.keys(devices)
  return []
})

const defaultCameraFps = computed(() => {
  const fps = Number(getByPath(studio.config, 'record.fps'))
  return Number.isFinite(fps) && fps > 0 ? fps : 30
})

function switchMode(next: Mode) {
  if (locked.value || mode.value === next) return
  stream.value?.stopAll()
  resetConnection()
  message.value = ''
  mode.value = next
}

async function start() {
  const changes = local.collect()
  if (!String(local.values['inference.checkpoint'] || '').trim()) {
    message.value = '请填写 checkpoint 路径。'
    return
  }
  try {
    if (!liveLocal.value && !String(local.values['dataset.repo_id'] || '').trim()) throw new Error('请填写数据集 repo_id。')
    if (liveLocal.value && executeArm.value && !confirmSafety.value) return
    if (liveLocal.value) {
      stream.value?.stopAll()
      for (const key of Object.keys(changes)) {
        if (key.startsWith('dataset.') || key === 'inference.split') delete changes[key]
      }
    }
    await launch(changes, {
      local_mode: !liveLocal.value ? 'offline' : isRealRobot.value ? 'execute' : 'preview',
      confirm: liveLocal.value && isRealRobot.value,
    })
    confirmSafety.value = false
  } catch (cause) {
    message.value = errorMessage(cause)
  }
}

async function check() {
  try {
    await validate(local.collect())
  } catch (cause) {
    message.value = errorMessage(cause)
  }
}

/** 远端连接参数：表单改动优先，其次取已保存的配置。 */
function remotePayload() {
  const changes = remote.collect()
  const pick = (key: string) => (key in changes ? changes[key] : getByPath(studio.config, key))
  const url = String(pick('remote.url') ?? '').trim()
  const token = String(pick('remote.token') ?? '').trim()
  const timeout = Number(pick('remote.timeout_s'))
  const payload: { url: string; token?: string; timeout_s?: number } = { url }
  if (token) payload.token = token
  if (Number.isFinite(timeout) && timeout > 0) payload.timeout_s = timeout
  return payload
}

function formatAction(action: number[]) {
  if (!Array.isArray(action) || !action.length) return '[]'
  const items = action.map((item) =>
    Number.isFinite(Number(item)) ? Number(item).toFixed(4) : String(item),
  )
  return `[${items.join(', ')}]`
}

const actionLimitMs = computed(() => Number(getByPath(studio.config, 'safety.max_action_age_s')) * 1000)

function formatLatency(ms: number) {
  const warning = ms >= actionLimitMs.value ? '，已达到真机动作时限，请仅做只读演练' : ''
  return `${Math.round(ms)}ms${warning}`
}

async function pingRemote() {
  message.value = ''
  remoteError.value = ''
  pingText.value = ''
  predictText.value = ''
  const payload = remotePayload()
  if (!payload.url) {
    remoteError.value = '请先填写远端推理地址。'
    return
  }
  pinging.value = true
  try {
    const result = await pingRemoteInference(payload)
    if (result.status === 401) return rejectAuth(!!payload.token)
    if (result.ok) authRejected.value = false
    if (!result.ok) {
      remoteError.value = result.message || `远端返回状态 ${result.status}`
      return
    }
    pingText.value = `状态 ${result.status} · ${formatLatency(result.latency_ms)}`
  } catch (cause) {
    remoteError.value = `连接失败：${errorMessage(cause)}`
  } finally {
    pinging.value = false
  }
}

/** 明确提示真实观测的发送目的地，采样时从臂保持只读。 */
async function predictSingleFrame() {
  message.value = ''
  remoteError.value = ''
  predictText.value = ''
  const payload = remotePayload()
  if (!payload.url) {
    remoteError.value = '请先填写远端推理地址。'
    return
  }
  if (!window.confirm(`将只读采集一帧关节位置和相机图像并发送至 ${payload.url}，不会驱动电机。继续？`)) return
  stream.value?.stopAll()
  predicting.value = true
  try {
    const result = await predictRemote({
      ...payload,
      capture: true,
      preview_low_bandwidth: lowBandwidth.value,
    })
    if (!result.ok) {
      if (/^HTTP 401\b/.test(result.message)) return rejectAuth(!!payload.token)
      remoteError.value = result.message || '远端未返回动作'
      return
    }
    predictText.value = `${formatAction(result.action)} · ${formatLatency(result.latency_ms)}`
  } catch (cause) {
    remoteError.value = `预测失败：${errorMessage(cause)}`
  } finally {
    predicting.value = false
  }
}

async function startRemote() {
  message.value = ''
  if (sequenceError.value || authRejected.value || locked.value) return
  if (executeArm.value && !confirmSafety.value) {
    message.value = '真机推理需要勾选现场安全确认。'
    return
  }
  const payload = remotePayload()
  if (!payload.url) {
    message.value = '请填写远端推理地址。'
    return
  }

  const changes = remote.collect()
  const maxSteps = Number(
    'inference.max_steps' in changes
      ? changes['inference.max_steps']
      : getByPath(studio.config, 'inference.max_steps'),
  )
  const overrides: Record<string, unknown> = {
    ...changes,
    'remote.url': payload.url,
    'remote.preview_low_bandwidth': lowBandwidth.value,
  }
  if (asyncAvailable.value) overrides['remote.async_enabled'] = asyncEnabled.value
  if (asyncEnabled.value) {
    overrides['remote.chunk_size'] = Number(chunkSize.value)
    overrides['remote.control_hz'] = Number(controlHz.value)
  }
  if (payload.timeout_s !== undefined) overrides['remote.timeout_s'] = payload.timeout_s
  else delete overrides['remote.timeout_s']
  if (Number.isFinite(maxSteps)) overrides['inference.max_steps'] = maxSteps
  else delete overrides['inference.max_steps']
  delete overrides['remote.token']
  if (payload.url === getByPath(studio.config, 'remote.url')) delete overrides['remote.url']
  stream.value?.stopAll()
  remoteError.value = ''
  await launch(overrides, {
    confirm: confirmSafety.value, action: 'remote', execute_remote: isRealRobot.value,
    remote_token: payload.token,
  })
  confirmSafety.value = false
}

/** 测试前先停止所有 MJPEG 预览，避免测试相机被占用。 */
function openCameraTest() {
  stream.value?.stopAll()
  cameraTestOpen.value = true
}

async function onCameraBound() {
  try {
    await stream.value?.refresh()
    await studio.loadConfig()
  } catch (cause) {
    message.value = `相机已保存，但刷新配置失败：${errorMessage(cause)}`
  }
}

async function onCameraUnbound() {
  try {
    await stream.value?.refresh()
    await studio.loadConfig()
  } catch (cause) {
    message.value = `相机已解绑，但刷新配置失败：${errorMessage(cause)}`
  }
}

const inferenceTitle = computed(() => mode.value === 'local' ? '本地推理' : '远程推理')
const inferenceItems = computed(() => {
  const items: SubNavItem[] = [
    { title: '本地推理', summary: mode.value === 'local' ? inferenceSummary.value : '本机模型与设备',
      group: '参数', target: '.page-header', disabled: locked.value && mode.value !== 'local' },
    { title: '远程推理', summary: mode.value === 'remote' ? inferenceSummary.value : '主机端与服务器端',
      group: '参数', target: '.page-header', disabled: locked.value && mode.value !== 'remote' },
  ]
  if (server.value) {
    items.push({ title: '服务器端部署', summary: '启动与部署说明', group: '功能', target: '.server-deployment' })
  } else {
    items.push({
      title: deviceMode.value ? '推理确认' : '回放操作',
      summary: deviceMode.value ? '只读与真机安全确认' : '校验配置与离线回放',
      group: '功能',
      target: deviceMode.value ? '.inference-layout .safety-line' : '.inference-layout .local-actions',
    })
    if (deviceMode.value) {
      items.push({ title: '相机画面', summary: '实时预览与相机测试', group: '参数', target: '[data-layout-id="stream"]' })
    }
    if (mode.value === 'remote') {
      items.push(
        { title: '连接服务器', summary: 'SSH 隧道设置', group: '功能', target: '.inference-layout .connection-controls' },
        { title: '使用说明', summary: '远程验证与执行', group: '功能', target: '[data-layout-id="remote-help"]' },
      )
    }
  }
  return items
})
const section = ref<string>(inferenceTitle.value)
function selectSection(title: string) {
  if (title === '本地推理' || title === '远程推理') {
    const next = title === '本地推理' ? 'local' : 'remote'
    switchMode(next)
    if (mode.value !== next) return
  }
  section.value = title
}
watch([inferenceTitle, deviceMode, role], () => { section.value = inferenceTitle.value })
const showInputs = computed(() => subCollapsed.value || section.value === inferenceTitle.value)
const showActions = computed(() => subCollapsed.value || ['推理确认', '回放操作'].includes(section.value))
const showConnection = computed(() => section.value === '连接服务器' && mode.value === 'remote' && !server.value)
const showForm = computed(() => showInputs.value || showActions.value || showConnection.value)
const showCamera = computed(() => subCollapsed.value || section.value === '相机画面')
</script>

<template>
  <SubNav :section="section" :items="inferenceItems" @update:section="selectSection" />
  <PageHeader title="模型推理" :description="description">
    <template #actions>
      <PolicySelect v-if="mode === 'local' || server" :inert="connecting" />
      <div v-if="subCollapsed" class="mode-switch" role="group" aria-label="推理模式">
        <button
          class="btn"
          :class="{ active: mode === 'local' }"
          type="button"
          :disabled="locked"
          @click="switchMode('local')"
        >
          本地推理
        </button>
        <button
          class="btn"
          :class="{ active: mode === 'remote' }"
          type="button"
          :disabled="locked"
          @click="switchMode('remote')"
        >
          远程推理
        </button>
      </div>
      <RouterLink to="/jobs" class="btn ghost">运行记录</RouterLink>
    </template>
  </PageHeader>

  <div v-if="mode === 'remote'" class="role-bar">
    <span>本机角色</span>
    <div class="mode-switch" role="group" aria-label="本机角色">
      <button class="btn" :class="{ active: !server }" :aria-pressed="!server" type="button"
        :disabled="locked" @click="switchRole('host')">主机端</button>
      <button class="btn" :class="{ active: server }" :aria-pressed="server" type="button"
        :disabled="locked" @click="switchRole('server')">服务器端</button>
    </div>
    <ol v-if="!server" class="connection-steps" aria-label="建议验证顺序">
      <li :class="{ checked: String(remote.values['remote.url'] ?? '').trim() }">填写地址</li>
      <li :class="{ checked: pingText }">服务连通</li>
      <li :class="{ checked: predictText }">单帧验证</li>
      <li>只读演练</li>
    </ol>
  </div>
  <div class="wide-layout inference-layout">
    <PageSection v-show="showForm" v-panel-size data-layout-id="parameters"
      :title="subCollapsed ? inferenceTitle : section">
      <div class="panel-body">
        <div v-show="showInputs && (mode === 'local' || server)" class="paths" :inert="connecting">
          <label v-if="!server" class="check-row local-source">
            <input v-model="liveLocal" type="checkbox" :disabled="busy" />
            <span>接入从臂和相机（默认只读）</span>
          </label>
          <DatasetFields v-if="!server" v-show="!liveLocal" ref="dataset" :values="local.values" :ready="ready"
            :disabled="busy" hide-fractions @loaded="restore" />
          <div class="field">
            <div class="path-head">
              <label class="field-label" for="inference.checkpoint">Checkpoint 路径</label>
              <button class="btn ghost" type="button" :disabled="busy || studio.loading || !studio.selectedPolicy || scanning" @click="scan">
                {{ scanning ? '扫描中…' : '扫描权重' }}
              </button>
            </div>
            <RecordHistoryInput ref="checkpointField" :option-labels="checkpointLabels" id="inference.checkpoint" label="Checkpoint 路径" read-only-list
              v-model="local.values['inference.checkpoint']" :options="checkpoints" :disabled="busy || studio.loading || !studio.selectedPolicy"
              :placeholder="studio.selectedPolicy ? 'bc.pt 或 pretrained_model 目录' : '请先选择策略'"
              empty-text="暂无记录，可扫描权重或手动填写" />
            <p v-if="scanNotice" class="note" role="status">{{ scanNotice }}</p>
          </div>
          <FieldHelp v-if="server" title="如何选择策略和权重路径？">
            <p>从训练记录查看策略名称，在右上角选中相同策略，点「扫描权重」，再从路径下拉列表选择对应训练步数。</p>
            <p>权重默认位于 <code>{{ studio.config.logging?.train_root || 'outputs/train' }}/模型运行名/checkpoints/步数/</code>。BC 选择 <code>bc.pt</code>，其他策略选择完整的 <code>pretrained_model</code> 目录。若粘贴其中的续训配置 train_config.json，界面会自动改用所属目录。</p>
            <p>在其他机器训练时，先将可信权重和配套文件复制到服务器，再填写服务器本地路径。</p>
          </FieldHelp>
          <ConfigForm :fields="server ? visibleLocalFields.filter(f => f.key === 'inference.device') : visibleLocalFields" :values="local.values" :disabled="busy" />
          <FieldHelp v-if="server" title="如何确认推理设备？">
            <p>在启动 ILBench 的 Python 环境运行下方命令。返回 <code>True</code> 时可选 cuda，否则选 cpu 并确认模型支持 CPU。</p>
            <code>python -c "import torch; print(torch.cuda.is_available())"</code>
          </FieldHelp>
        </div>
        <RemoteConnection v-if="mode === 'remote'" v-show="showInputs || showConnection"
          :key="role" v-model:pending="connecting" v-model:local-port="localPort"
          :role="role" :port="port" :disabled="busy || saving || predicting || pinging || studio.loading"
          :policy="studio.selectedPolicy" :checkpoint="local.values['inference.checkpoint'] || ''"
          :device="local.values['inference.device']" @reset="resetConnection"
          @connected="remote.values['remote.url'] = $event" />
        <div v-if="mode === 'remote' && !server" v-show="showInputs" class="paths" :inert="connecting">
          <div class="field">
            <label class="field-label" for="remote.url">远端推理地址</label>
            <RecordHistoryInput id="remote.url" label="远端推理地址" read-only-list
              v-model="remote.values['remote.url']" :options="history.urls ?? []" :placeholder="tunnel"
              :disabled="busy || predicting || pinging" />
            <span class="field-hint">更改地址后请重新输入令牌。</span>
          </div>
          <FieldHelp title="如何获取远端推理地址？">
            <p>「一键连接」会自动填入隧道地址，当前转发地址为 <code>{{ tunnel }}</code>。更改本地转发端口后，以实际返回的地址为准。两端默认端口可在 <code>configs/remote/default.yaml</code> 的 <code>server.port</code> 核对。</p>
            <p>使用其他服务时，请向部署者获取完整的预测接口地址，确认可信后再输入令牌。</p>
          </FieldHelp>
          <div ref="tokenField">
            <ConfigForm :fields="remoteFields.slice(1, 2)" :values="remote.values" :disabled="busy || predicting || pinging" />
            <p class="note">重连 SSH 后请重新填写访问令牌。请在服务器启动前复制服务令牌。</p>
          </div>
          <FieldHelp title="如何获取访问令牌？">
            <p>向服务器操作者获取启动策略服务时填写的「服务令牌」。使用第三方服务时请向管理员获取。不要填写 SSH 密码或私钥。</p>
          </FieldHelp>
          <ConfigForm :fields="remoteFields.slice(2)" :values="remote.values" :disabled="busy || predicting || pinging" />
          <FieldHelp title="如何设置请求超时和最大测试帧数？">
            <p>这两项已从配置载入。请求超时以秒为单位，可根据单帧预测耗时留出余量。调整它不会放宽真机动作时效限制。</p>
            <p>最大测试帧数限制本次推理步数。首次验证可填 10，先只读运行，确认结果后再增加。</p>
          </FieldHelp>
        </div>
        <button v-if="!server" v-show="showInputs" type="button" class="btn save" :disabled="connecting || saving || busy || !loaded || (mode === 'local' && !studio.selectedPolicy)"
          @click="savePaths">{{ mode === 'local' ? '保存路径' : '保存地址' }}</button>
        <div v-show="showActions || server">
          <p v-if="!subCollapsed && !server" class="note">{{ inferenceSummary }}</p>
          <div v-if="mode === 'remote' && !server" class="sequence-options">
            <label class="check-row">
              <input v-model="asyncEnabled" type="checkbox" :disabled="locked || !asyncAvailable" />
              <span>异步动作序列与主机本地控制</span>
            </label>
            <p v-if="ready && !asyncAvailable" class="note">当前主机配置不支持动作序列，请更新并重启工作台。</p>
            <template v-if="asyncEnabled">
              <div class="form-grid">
                <label class="field">
                  <span class="field-label">每组动作数</span>
                  <input v-model.number="chunkSize" type="number" min="2" max="50" step="1" :disabled="locked" />
                </label>
                <label class="field">
                  <span class="field-label">主机控制频率（Hz）</span>
                  <input v-model.number="controlHz" type="number" min="1" max="50" step="1" :disabled="locked" />
                </label>
              </div>
              <p v-if="sequenceError" class="error-text" role="alert">{{ sequenceError }}</p>
              <p class="note">两端需更新，模型需支持分块预测。控制频率应与模型训练帧率一致。单帧预测仍只返回一个动作。</p>
              <p class="note">主机按节拍校验动作，拒绝下发过期动作。增加每组动作数不会延长时限。秒级延迟下请仅做只读演练。</p>
            </template>
          </div>
          <div v-if="deviceMode" class="safety-line" :inert="connecting">
            <label class="check-row">
              <input v-model="executeArm" type="checkbox" :disabled="locked || (mode === 'remote' && lowBandwidth)" />
              <span>真机推理（把动作下发给从臂）</span>
            </label>
            <label v-if="executeArm" class="check-row confirm-row">
              <input v-model="confirmSafety" type="checkbox" :disabled="busy" />
              <span>我确认现场安全，允许驱动真实机械臂</span>
            </label>
            <p class="note robot-hint"><span v-if="mode === 'remote'">只读推理也会向该地址发送关节位置和相机画面。</span>真机执行会使能电机并让夹爪回零，请确认现场安全。</p>
          </div>

        <div v-if="mode === 'local'" class="form-actions local-actions">
          <span class="form-message">{{ message }}</span>
          <button class="btn" type="button" :disabled="busy || studio.loading || !studio.selectedPolicy" @click="check">校验配置</button>
          <button class="btn" :class="isRealRobot ? 'danger' : 'primary'" type="button"
            :disabled="busy || studio.loading || !studio.selectedPolicy || (liveLocal && executeArm && !confirmSafety)" @click="start">
            {{ busy ? '正在提交…' : !liveLocal ? '开始离线回放' : isRealRobot ? '开始本地推理（真机）' : '开始本地推理（只读）' }}
          </button>
        </div>
        <p v-else-if="server" class="form-message">{{ message }}</p>
        <template v-else>
          <label class="check-row">
            <input v-model="lowBandwidth" type="checkbox" :disabled="locked || executeArm" />
            <span>低带宽预览（仅限单帧和只读演练）</span>
          </label>
          <p v-if="lowBandwidth" class="note">保持分辨率，JPEG 质量降至 75，可能影响预测。关闭后才能选择真机推理。</p>
          <p v-if="actionLimitMs > 0" class="note">
            真机动作时限 {{ actionLimitMs }} ms，包含采样、网络传输和模型推理。调大请求超时不会延长此时限。
          </p>
          <div v-if="authRejected || (!remote.values['remote.token'] && !pingText)" class="form-actions">
            <span v-if="!authRejected" class="note">尚未填写访问令牌，内置策略服务需要验证令牌。</span>
            <button class="btn" type="button" :disabled="locked" @click="editAccessToken">填写访问令牌</button>
          </div>
          <div v-if="pingText || predictText || remoteError || authRejected" class="remote-result">
            <p v-if="pingText" class="note">连接：<b class="mono">{{ pingText }}</b></p>
            <p v-if="predictText" class="note">动作：<b class="mono">{{ predictText }}</b></p>
            <p v-if="remoteError" class="error-text">{{ remoteError }}</p>
          </div>

          <div class="form-actions">
            <span class="form-message">{{ message }}</span>
            <button class="btn" type="button" :disabled="locked" @click="pingRemote">
              {{ pinging ? '测试中…' : '测试连接' }}
            </button>
            <button class="btn" type="button" :disabled="locked || authRejected" @click="predictSingleFrame">
              {{ predicting ? '预测中…' : '单帧预测' }}
            </button>
            <button
              class="btn"
              :class="executeArm ? 'danger' : 'primary'"
              type="button"
              :disabled="locked || authRejected || !!sequenceError || (executeArm && !confirmSafety)"
              @click="startRemote"
            >
              {{
                busy
                  ? '正在提交…'
                  : executeArm
                    ? '开始远程推理（真机）'
                    : '开始远程推理（只读）'
              }}
            </button>
          </div>
        </template>
        </div>
      </div>
    </PageSection>

    <div v-show="subCollapsed || !showForm || showConnection || section === '回放操作'" class="wide-aside">
      <PageSection v-if="server" class="server-deployment" title="服务器端部署">
        <div class="panel-body deployment">
          <p>首次连接时，展开「SSH 配对」生成配对码，等待主机端申请并核对指纹后授权。选择训练时的策略、可信的本机权重和设备，生成并复制服务令牌。主机端需使用同一令牌，令牌不会写入历史。</p>
          <p>启动后保持服务运行，由主机端连接本机 SSH。每次只接受一个推理作业，关闭页面不会停止服务。</p>
          <details>
            <summary>使用终端启动</summary>
            <p>安装推理依赖和对应策略后端，在项目根目录执行。替换示例中的策略、路径和设备。</p>
            <pre>python scripts/serve_remote.py --policy bc --checkpoint models/run/bc.pt --device cpu</pre>
          </details>
        </div>
      </PageSection>
      <section v-else-if="deviceMode" v-show="showCamera" v-panel-size data-layout-id="stream" class="panel">
        <header class="panel-head">
          <span class="panel-title">实时画面</span>
          <div class="panel-tools">
            <span class="tag" data-kind="shared">MJPEG</span>
            <button class="btn ghost camera-test" type="button" :disabled="locked" @click="openCameraTest">
              测试相机
            </button>
          </div>
        </header>
        <div class="panel-body">
          <CameraStream ref="stream" :paused="!showCamera || busy || predicting || cameraTestOpen" />
          <p v-if="!cameraDevices.length" class="note stream-note">
            尚未配置相机。点击「测试相机」扫描设备并在弹窗中绑定，绑定结果会写入
            configs/camera 组。
          </p>
          <p class="note stream-note">接入设备时会停止预览，将相机交给推理作业。</p>
        </div>
      </section>

      <section v-else class="panel">
        <header class="panel-head"><span class="panel-title">离线回放</span></header>
        <div class="panel-body deployment">
          <p>选择策略与对应权重，使用已检查的数据集回放。离线模式不连接相机或机械臂。</p>
          <p>如需实时推理，请在「本地推理」中勾选「接入从臂和相机」，先进行只读演练。</p>
        </div>
      </section>

      <div v-if="mode === 'remote' && !server" v-show="!showCamera || subCollapsed" class="aside-grid">
        <PageSection v-show="subCollapsed || showConnection" v-panel-size data-layout-id="remote" :title="subCollapsed ? '连接服务器' : '连接说明'">
          <div class="panel-body deployment">
            <p>首次连接请展开「SSH 配对」。已有 SSH 配置时，直接填写目标并点击「一键连接」。</p>
            <details>
              <summary>1 · 准备服务器</summary>
              <p>在服务器安装训练时使用的依赖，复制对应权重和处理器，并核对相机键、任务和归一化设置。</p>
            </details>
            <details>
              <summary>2 · 从工作站连接</summary>
              <p>粘贴服务器端生成的配对码，点击「申请配对」。核对双方指纹，等待服务器授权后点击「一键连接」。</p>
              <p>在「远程推理」填写以下地址和同一令牌，依次测试连接、单帧预测和只读推理。每台服务同时只运行一个推理作业。</p>
              <pre>{{ tunnel }}</pre>
              <button class="btn" type="button" :disabled="locked"
                @click="remote.values['remote.url'] = tunnel; section = '远程推理'">填入隧道地址</button>
            </details>
          </div>
        </PageSection>

        <PageSection v-show="subCollapsed || section === '使用说明'" v-panel-size data-layout-id="remote-help" title="远程推理使用说明">
          <div class="panel-body">
            <ul class="check-list">
              <li>在可信服务器上先加载模型，配置相同的相机键、任务和归一化。填写完整预测地址（如 https://host/predict）。工作台不会上传权重或启动远端服务。</li>
              <li>「测试连接」只发 GET，将末尾 /predict 换成 /health，其他地址追加 /health。连通不代表模型能预测。</li>
              <li>「单帧预测」确认后只读采样一次。同步推理每步、异步推理每组 POST observations，state 为六个关节角和夹爪开度，images 按相机键传 Base64 JPEG。</li>
              <li>远端同步返回 action，异步返回 actions 序列。每个动作依次为 J1–J6 目标角（弧度）和夹爪（0 张开、1 闭合）。内置服务按作业重置策略状态。使用第三方服务时请自行重置。</li>
              <li>先只读检查预测。双重确认后才由本机限位、限制单步变化并下发。超时、反馈异常或动作无效时停止。可在运行记录点「停止」。</li>
            </ul>
          </div>
        </PageSection>
      </div>
    </div>
  </div>

  <CameraTestDialog
    v-if="cameraTestOpen"
    :default-fps="defaultCameraFps"
    @close="cameraTestOpen = false"
    @bound="onCameraBound"
    @unbound="onCameraUnbound"
  />
</template>

<style scoped>
.role-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin-bottom: 16px; color: var(--muted); font-size: 13px; }
.connection-steps {
  display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px;
  margin: 0; padding: 0; list-style: none; counter-reset: stage; font-size: 12px;
}
.connection-steps li { counter-increment: stage; display: flex; align-items: center; gap: 6px; }
.connection-steps li::before {
  content: counter(stage); display: grid; place-items: center; width: 20px; height: 20px;
  background: var(--bone-deep); border-radius: 50%; font-size: 11px;
}
.connection-steps .checked { color: var(--clay); }
.connection-steps .checked::before { content: '✓'; background: var(--clay-soft); }
.deployment { display: grid; gap: 12px; font-size: 12px; line-height: 1.65; overflow-wrap: anywhere; }
.deployment > *, .deployment p { margin: 0; min-width: 0; }
.deployment summary { cursor: pointer; font-weight: 600; }
.deployment details { border-top: 1px solid var(--line); padding-top: 10px; }
.deployment details p { margin-top: 8px; }
.deployment pre { white-space: pre-wrap; overflow-wrap: anywhere; background: var(--bone); border-radius: var(--radius-sm); padding: 10px; user-select: all; }

.mode-switch {
  display: flex;
  gap: 4px;
  padding: 3px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--bone-deep);
}

.mode-switch .btn {
  min-height: 30px;
  padding: 6px 11px;
  border-color: transparent;
  background: transparent;
  color: var(--ink-soft);
  font-size: 12px;
}

.mode-switch .btn.active {
  border-color: var(--line-strong);
  background: var(--paper);
  color: var(--ink);
}

.paths { display: grid; grid-template-columns: minmax(0, 1fr); gap: 15px; }
.path-head { display: flex; align-items: center; justify-content: space-between; }
.save { margin: 12px 0; }

.sequence-options { display: grid; gap: 10px; margin-bottom: 16px; }

.safety-line .confirm-row {
  margin-top: 9px;
  padding-top: 9px;
  border-top: 1px dashed var(--line-strong);
  border-radius: 0;
  color: var(--danger);
}

.robot-hint {
  margin-top: 10px;
  color: var(--danger);
}

.remote-result {
  display: grid;
  gap: 4px;
  margin-top: 16px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--bone);
}

.remote-result .note b {
  color: var(--ink);
  font-weight: 540;
  overflow-wrap: anywhere;
}

.stream-note {
  margin-top: 10px;
}

.panel-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.camera-test {
  min-height: 28px;
  padding: 5px 9px;
  border-color: var(--line);
  font-size: 11.5px;
}
</style>
