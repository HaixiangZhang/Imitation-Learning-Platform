<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import { pingRemoteInference, predictRemote } from '../api/inference'
import CameraStream from '../components/CameraStream.vue'
import CameraTestDialog from '../components/CameraTestDialog.vue'
import ConfigForm from '../components/ConfigForm.vue'
import PageHeader from '../components/PageHeader.vue'
import { useExperiment } from '../composables/useExperiment'
import { errorMessage, formatValue } from '../lib/format'
import { getByPath, useConfigForm, type FieldSpec } from '../lib/config'

type Mode = 'local' | 'remote'

const localFields: FieldSpec[] = [
  { key: 'dataset.repo_id', label: '数据集 repo_id', placeholder: 'local/pick_place' },
  { key: 'dataset.root', label: '本地路径', placeholder: 'data/recordings/pick_place' },
  { key: 'dataset.split_file', label: '固定划分文件', wide: true, placeholder: '可选' },
  {
    key: 'inference.checkpoint',
    label: 'Checkpoint 路径',
    wide: true,
    placeholder: 'BC 为 bc.pt，原生策略为 pretrained_model 目录',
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
    key: 'remote.url',
    label: '远端推理地址',
    wide: true,
    placeholder: 'http://192.168.1.20:9000/predict',
    help: '远端服务接收 POST <url>，请求体 {"observations": {...}}，返回 {"action": [...]}。',
  },
  { key: 'remote.token', label: '访问 token', placeholder: '可空' },
  { key: 'remote.timeout_s', label: '请求超时（秒）', type: 'number' },
  { key: 'inference.max_steps', label: '最大测试帧数', type: 'number' },
]

const mode = ref<Mode>('local')
const { studio, busy, message, validate, launch } = useExperiment('inference')
const config = computed(() => studio.config)
const local = useConfigForm(localFields, config)
const remote = useConfigForm(remoteFields, config)

const stream = ref<InstanceType<typeof CameraStream> | null>(null)
const streamCount = ref(-1)
const cameraTestOpen = ref(false)

const pinging = ref(false)
const predicting = ref(false)
const pingText = ref('')
const predictText = ref('')
const remoteError = ref('')

const executeArm = ref(false)
const confirmSafety = ref(false)
watch([mode, executeArm, () => remote.values['remote.url']], () => {
  confirmSafety.value = false
})
watch(() => remote.values['remote.url'], () => { remote.values['remote.token'] = '' })

const isRealRobot = computed(() => executeArm.value && confirmSafety.value)

const description = computed(() =>
  mode.value === 'local'
    ? '在真实数据集的测试划分上做离线推理，输出预测、目标、MSE 和延迟。'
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
  if (busy.value) return
  mode.value = next
  message.value = ''
  remoteError.value = ''
}

async function start() {
  const changes = local.collect()
  if (!changes['inference.checkpoint'] && !getByPath(studio.config, 'inference.checkpoint')) {
    message.value = '请填写 checkpoint 路径。'
    return
  }
  try {
    await launch(changes)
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

async function pingRemote() {
  remoteError.value = ''
  pingText.value = ''
  const payload = remotePayload()
  if (!payload.url) {
    remoteError.value = '请先填写远端推理地址。'
    return
  }
  pinging.value = true
  try {
    const result = await pingRemoteInference(payload)
    if (!result.ok) {
      remoteError.value = result.message || `远端返回状态 ${result.status}`
      return
    }
    pingText.value = `状态 ${result.status} · ${Math.round(result.latency_ms)}ms`
  } catch (cause) {
    remoteError.value = `连接失败：${errorMessage(cause)}`
  } finally {
    pinging.value = false
  }
}

/** 明确提示真实观测的发送目的地，采样时从臂保持只读。 */
async function predictSingleFrame() {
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
    })
    if (!result.ok) {
      remoteError.value = result.message || '远端未返回动作'
      return
    }
    predictText.value = `${formatAction(result.action)} · ${Math.round(result.latency_ms)}ms`
  } catch (cause) {
    remoteError.value = `预测失败：${errorMessage(cause)}`
  } finally {
    predicting.value = false
  }
}

async function startRemote() {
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
  }
  if (payload.timeout_s !== undefined) overrides['remote.timeout_s'] = payload.timeout_s
  else delete overrides['remote.timeout_s']
  if (Number.isFinite(maxSteps)) overrides['inference.max_steps'] = maxSteps
  else delete overrides['inference.max_steps']
  delete overrides['remote.token']
  if (payload.url === getByPath(studio.config, 'remote.url')) delete overrides['remote.url']
  stream.value?.stopAll()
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
</script>

<template>
  <PageHeader title="模型推理" :description="description">
    <template #actions>
      <div class="mode-switch" role="group" aria-label="推理模式">
        <button
          class="btn"
          :class="{ active: mode === 'local' }"
          type="button"
          :disabled="busy"
          @click="switchMode('local')"
        >
          本地推理
        </button>
        <button
          class="btn"
          :class="{ active: mode === 'remote' }"
          type="button"
          :disabled="busy"
          @click="switchMode('remote')"
        >
          远程推理
        </button>
      </div>
      <RouterLink to="/jobs" class="btn ghost">运行记录</RouterLink>
    </template>
  </PageHeader>

  <div class="wide-layout">
    <section class="panel">
      <header class="panel-head">
        <span class="panel-title">{{ mode === 'local' ? '推理参数' : '远程推理参数' }}</span>
        <span class="tag" :data-kind="mode === 'local' ? 'tune' : 'shared'">
          {{ mode === 'local' ? '可调参数' : '远端参数' }}
        </span>
      </header>
      <div class="panel-body">
        <template v-if="mode === 'local'">
          <ConfigForm :fields="localFields" :values="local.values" :disabled="busy" />
          <p class="note local-hint">本地推理不支持真机下发，真机请使用远程推理。</p>
          <div class="form-actions">
            <span class="form-message">{{ message }}</span>
            <button class="btn" type="button" :disabled="busy" @click="check">校验配置</button>
            <button class="btn primary" type="button" :disabled="busy" @click="start">
              {{ busy ? '正在提交…' : '开始推理' }}
            </button>
          </div>
        </template>

        <template v-else>
          <ConfigForm :fields="remoteFields" :values="remote.values" :disabled="busy" />

          <div class="safety-line">
            <label class="check-row">
              <input v-model="executeArm" type="checkbox" :disabled="busy" />
              <span>真机推理（把动作下发给从臂）</span>
            </label>
            <label v-if="executeArm" class="check-row confirm-row">
              <input v-model="confirmSafety" type="checkbox" :disabled="busy" />
              <span>我确认现场安全，允许驱动真实机械臂</span>
            </label>
            <p class="note robot-hint">只读推理也会发送关节位置和相机画面。真机执行会使能电机并让夹爪回零，请确认现场安全。</p>
          </div>

          <div v-if="pingText || predictText || remoteError" class="remote-result">
            <p v-if="pingText" class="note">连接：<b class="mono">{{ pingText }}</b></p>
            <p v-if="predictText" class="note">动作：<b class="mono">{{ predictText }}</b></p>
            <p v-if="remoteError" class="error-text">{{ remoteError }}</p>
          </div>

          <div class="form-actions">
            <span class="form-message">{{ message }}</span>
            <button class="btn" type="button" :disabled="busy || pinging" @click="pingRemote">
              {{ pinging ? '测试中…' : '测试连接' }}
            </button>
            <button class="btn" type="button" :disabled="busy || predicting" @click="predictSingleFrame">
              {{ predicting ? '预测中…' : '单帧预测' }}
            </button>
            <button
              class="btn"
              :class="isRealRobot ? 'danger' : 'primary'"
              type="button"
              :disabled="busy || predicting || (executeArm && !confirmSafety)"
              @click="startRemote"
            >
              {{
                busy
                  ? '正在提交…'
                  : isRealRobot
                    ? '开始远程推理（真机）'
                    : '开始远程推理（只读）'
              }}
            </button>
          </div>
        </template>
      </div>
    </section>

    <div class="wide-aside">
      <section v-if="mode === 'remote' || streamCount !== 0" class="panel">
        <header class="panel-head">
          <span class="panel-title">实时画面</span>
          <div class="panel-tools">
            <span class="tag" data-kind="shared">MJPEG</span>
            <button class="btn ghost camera-test" type="button" @click="openCameraTest">
              测试相机
            </button>
          </div>
        </header>
        <div class="panel-body">
          <CameraStream ref="stream" @availability="streamCount = $event" />
          <p v-if="!cameraDevices.length" class="note stream-note">
            尚未配置相机。点击「测试相机」扫描设备并在弹窗中绑定，绑定结果会写入
            configs/camera 组。
          </p>
          <p class="note stream-note">预览会占用相机，推理前请先停止预览。</p>
        </div>
      </section>

      <div v-if="mode === 'local'" class="aside-grid">
        <section class="panel">
          <header class="panel-head"><span class="panel-title">Checkpoint</span></header>
          <div class="panel-body">
            <div class="summary-list">
              <div>
                <span>当前路径</span>
                <b class="mono">{{ formatValue(getByPath(studio.config, 'inference.checkpoint')) }}</b>
              </div>
              <div>
                <span>策略</span>
                <b class="mono">{{ studio.policy }}</b>
              </div>
            </div>
            <p class="panel-note">
              BC 使用训练输出的 <span class="inline-code">bc.pt</span>；ACT、SmolVLA 等原生策略使用
              <span class="inline-code">pretrained_model</span> 目录。
            </p>
          </div>
        </section>

        <section class="panel">
          <header class="panel-head"><span class="panel-title">说明</span></header>
          <div class="panel-body">
            <ul class="check-list">
              <li>本地模式只做离线推理，不向真实硬件下发动作。</li>
              <li>推理使用与训练一致的图像键、归一化和动作反归一化。</li>
              <li>模型输出必须是物理单位，安全门控不属于本页。</li>
            </ul>
          </div>
        </section>
      </div>

      <div v-else class="aside-grid">
        <section class="panel">
          <header class="panel-head"><span class="panel-title">远端服务</span></header>
          <div class="panel-body">
            <div class="summary-list">
              <div>
                <span>地址</span>
                <b class="mono">{{ formatValue(remote.values['remote.url']) }}</b>
              </div>
              <div>
                <span>token</span>
                <b>{{ remote.values['remote.token'] ? '已填写' : '未填写' }}</b>
              </div>
              <div>
                <span>超时</span>
                <b class="mono">{{ formatValue(remote.values['remote.timeout_s']) }}</b>
              </div>
            </div>
            <p class="panel-note">
              远端服务需要接收 <span class="inline-code">POST &lt;url&gt;</span>，请求体为
              <span class="inline-code">{"observations": {...}}</span>，返回
              <span class="inline-code">{"action": [...]}</span>。
            </p>
          </div>
        </section>

        <section class="panel">
          <header class="panel-head"><span class="panel-title">说明</span></header>
          <div class="panel-body">
            <ul class="check-list">
              <li>「测试连接」「单帧预测」只验证连通性，不驱动机械臂。</li>
              <li>本页没有关节数据，观测里的 state 传空数组、images 传空对象。</li>
              <li>真机推理必须勾选两项确认，否则按 dry-run 提交。</li>
              <li>远端返回的动作必须是物理单位，安全门控仍由本机负责。</li>
            </ul>
          </div>
        </section>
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

.local-hint {
  margin-top: 16px;
}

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
