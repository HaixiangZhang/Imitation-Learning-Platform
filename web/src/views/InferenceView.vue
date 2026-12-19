<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import { pingRemoteInference, predictRemote } from '../api/inference'
import CameraStream from '../components/CameraStream.vue'
import CameraTestDialog from '../components/CameraTestDialog.vue'
import ConfigForm from '../components/ConfigForm.vue'
import PolicySelect from '../components/PolicySelect.vue'
import PageHeader from '../components/PageHeader.vue'
import { useExperiment } from '../composables/useExperiment'
import { errorMessage, formatValue } from '../lib/format'
import { getByPath, useConfigForm, type FieldSpec } from '../lib/config'

type Mode = 'local' | 'remote'

const localFields: FieldSpec[] = [
  { key: 'dataset.repo_id', blank: true, label: '数据集 repo_id', placeholder: '填写数据集标识' },
  { key: 'dataset.root', blank: true, label: '本地路径', placeholder: '填写本地目录' },
  { key: 'dataset.split_file', blank: true, label: '固定划分文件', wide: true, placeholder: '可选' },
  {
    key: 'inference.checkpoint', blank: true,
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
    key: 'remote.url', blank: true,
    label: '远端推理地址',
    wide: true,
    placeholder: 'http://127.0.0.1:9000/predict',
    help: '填写策略服务的 /predict 地址。更改地址后请重新输入令牌。',
  },
  { key: 'remote.token', label: '访问令牌', placeholder: '内置策略服务必填' },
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

const liveLocal = ref(false)
const deviceMode = computed(() => mode.value === 'remote' || liveLocal.value)
const visibleLocalFields = computed(() => liveLocal.value
  ? localFields.filter(f => !f.key.startsWith('dataset.') && f.key !== 'inference.split')
  : localFields)
const executeArm = ref(false)
const confirmSafety = ref(false)
watch([mode, liveLocal, () => studio.policy], () => { executeArm.value = false })
watch([mode, liveLocal, executeArm, () => studio.policy, local.values, remote.values], () => {
  confirmSafety.value = false
})
watch(() => remote.values['remote.url'], () => { remote.values['remote.token'] = '' })

const isRealRobot = computed(() => executeArm.value && confirmSafety.value)

const description = computed(() =>
  mode.value === 'local'
    ? '使用本机模型回放数据集，或接入从臂和相机，先只读演练再执行。'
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
      <PolicySelect v-if="mode === 'local'" />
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
    <section v-panel-size data-layout-id="parameters" class="panel">
      <header class="panel-head">
        <span class="panel-title">{{ mode === 'local' ? '推理参数' : '远程推理参数' }}</span>
        <span class="tag" :data-kind="mode === 'local' ? 'tune' : 'shared'">
          {{ mode === 'local' ? '可调参数' : '远端参数' }}
        </span>
      </header>
      <div class="panel-body">
        <template v-if="mode === 'local'">
          <label class="check-row local-source">
            <input v-model="liveLocal" type="checkbox" :disabled="busy" />
            <span>接入从臂和相机（默认只读）</span>
          </label>
          <ConfigForm :fields="visibleLocalFields" :values="local.values" :disabled="busy" />
        </template>
        <ConfigForm v-else :fields="remoteFields" :values="remote.values" :disabled="busy || predicting || pinging" />
          <div v-if="deviceMode" class="safety-line">
            <label class="check-row">
              <input v-model="executeArm" type="checkbox" :disabled="busy" />
              <span>真机推理（把动作下发给从臂）</span>
            </label>
            <label v-if="executeArm" class="check-row confirm-row">
              <input v-model="confirmSafety" type="checkbox" :disabled="busy" />
              <span>我确认现场安全，允许驱动真实机械臂</span>
            </label>
            <p class="note robot-hint"><span v-if="mode === 'remote'">只读推理也会向该地址发送关节位置和相机画面。</span>真机执行会使能电机并让夹爪回零，请确认现场安全。</p>
          </div>

        <div v-if="mode === 'local'" class="form-actions">
          <span class="form-message">{{ message }}</span>
          <button class="btn" type="button" :disabled="busy" @click="check">校验配置</button>
          <button class="btn" :class="isRealRobot ? 'danger' : 'primary'" type="button"
            :disabled="busy || (liveLocal && executeArm && !confirmSafety)" @click="start">
            {{ busy ? '正在提交…' : !liveLocal ? '开始离线回放' : isRealRobot ? '开始本地推理（真机）' : '开始本地推理（只读）' }}
          </button>
        </div>
        <template v-else>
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
              :disabled="busy || pinging || predicting || (executeArm && !confirmSafety)"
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
      <section v-if="mode === 'remote' || streamCount !== 0" v-panel-size data-layout-id="stream" class="panel">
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
          <p class="note stream-note">接入设备时会停止预览，将相机交给推理作业。</p>
        </div>
      </section>

      <div v-if="mode === 'local'" class="aside-grid">
        <section v-panel-size data-layout-id="checkpoint" class="panel">
          <header class="panel-head"><span class="panel-title">Checkpoint</span></header>
          <div class="panel-body">
            <div class="summary-list">
              <div>
                <span>当前路径</span>
                <b class="mono">{{ formatValue(local.values['inference.checkpoint']) }}</b>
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

        <section v-panel-size data-layout-id="local-help" class="panel">
          <header class="panel-head"><span class="panel-title">本地推理使用说明</span></header>
          <div class="panel-body">
            <ul class="check-list">
              <li>选择训练时的策略和 checkpoint。默认回放数据集，计算 MSE 和延迟，不连接从臂。</li>
              <li>勾选「接入从臂和相机」后，模型在本机处理实时关节和 RGB 图像。单相机自动匹配模型相机名，多相机需按名称绑定。先用少量帧只读演练，在运行记录查看 predictions.json。</li>
              <li>确认动作顺序、单位、延迟及工作区安全后，勾选真机和现场确认。需要中止时在运行记录点「停止」。</li>
            </ul>
          </div>
        </section>
      </div>

      <div v-else class="aside-grid">
        <section v-panel-size data-layout-id="remote" class="panel">
          <header class="panel-head"><span class="panel-title">部署到 GPU 电脑</span></header>
          <div class="panel-body deployment">
            <p>GPU 电脑只运行策略服务，本机负责相机、关节反馈、限幅和下发。</p>
            <details>
              <summary>1 · 准备模型并启动服务</summary>
              <p>复制同版本的 src/、configs/ 和 pyproject.toml，在项目根目录使用与训练一致的 CUDA 版 PyTorch 环境。先验证输出为 True。</p>
              <pre>python -c "import torch; print(torch.cuda.is_available())"
python -m pip install -e '.[inference]'</pre>
              <p>BC 示例：复制训练生成的 bc.pt 到 models/run/bc.pt。在 Bash 中输入自设的高强度令牌，启动后保持终端运行。</p>
              <pre>read -rsp 'Token: ' ILBENCH_REMOTE_TOKEN
export ILBENCH_REMOTE_TOKEN
python -m ilbench.policy_server policy=bc inference.checkpoint=models/run/bc.pt inference.device=cuda</pre>
              <p>ACT、SmolVLA 等需另装训练所用版本的 LeRobot 和策略依赖。替换 policy，checkpoint 填完整 pretrained_model 目录。同步离线底模、处理器和任务指令。</p>
            </details>
            <details>
              <summary>2 · 从工作站连接</summary>
              <p>将 user@GPU_HOST 换成 GPU 电脑的 SSH 用户和地址，在本机执行并保持连接。</p>
              <pre>ssh -N -L 127.0.0.1:9000:127.0.0.1:9000 user@GPU_HOST</pre>
              <p>在左侧填写以下地址和同一令牌，依次测试连接、单帧预测和只读推理。每台服务同时只运行一个推理作业。</p>
              <pre>http://127.0.0.1:9000/predict</pre>
              <button class="btn" type="button" :disabled="busy || predicting || pinging"
                @click="remote.values['remote.url'] = 'http://127.0.0.1:9000/predict'">填入隧道地址</button>
            </details>
          </div>
        </section>

        <section v-panel-size data-layout-id="remote-help" class="panel">
          <header class="panel-head"><span class="panel-title">远程推理使用说明</span></header>
          <div class="panel-body">
            <ul class="check-list">
              <li>在可信服务器上先加载模型，配置相同的相机键、任务和归一化。填写完整预测地址（如 https://host/predict）。工作台不会上传权重或启动远端服务。</li>
              <li>「测试连接」只发 GET，将末尾 /predict 换成 /health，其他地址追加 /health。连通不代表模型能预测。</li>
              <li>「单帧预测」确认后只读采样一次。连续推理每步 POST observations，state 为六个关节角和夹爪开度，images 按相机键传 Base64 JPEG。</li>
              <li>远端返回 action，依次为 J1–J6 目标角（弧度）和夹爪（0 张开、1 闭合）。内置服务按作业重置策略状态。使用第三方服务时请自行重置。</li>
              <li>先只读检查预测。双重确认后才由本机限位、限制单步变化并下发。超时、反馈异常或动作无效时停止。可在运行记录点「停止」。</li>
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

.local-source {
  margin-bottom: 16px;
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
