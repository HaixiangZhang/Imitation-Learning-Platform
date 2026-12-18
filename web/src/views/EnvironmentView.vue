<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import TeleopSettings from '../components/TeleopSettings.vue'
import PageHeader from '../components/PageHeader.vue'
import { listDocs, readDoc, saveDoc } from '../api/docs'
import { checkTeleop, startTeleop, stepTeleop } from '../api/teleop'
import type { DocFile } from '../api/types/docs'
import type { TeleopMode } from '../api/types/teleop'
import { useTeleopSession } from '../composables/useTeleopSession'
import { useToast } from '../composables/useToast'
import { errorMessage } from '../lib/format'
import { useStudio } from '../stores/studio'

const toast = useToast()
const studio = useStudio()

/* ---------- 运行时 / 硬件信息 ---------- */

const runtimeOpen = ref(true)

const runtime = computed(() => studio.runtime)
const interpreter = computed(() => runtime.value?.python?.executable || '—')
const pythonVersion = computed(() => runtime.value?.python?.version || '—')
const packages = computed(() =>
  Object.entries(runtime.value?.packages ?? {}).map(([name, version]) => ({
    name,
    version,
    installed: Boolean(version),
  })),
)
const ports = computed(() => runtime.value?.serial_ports ?? [])
const cameras = computed(() => runtime.value?.cameras ?? [])

const gpuSummary = computed(() => {
  const gpu = runtime.value?.gpu
  if (!gpu) return '未提供'
  if (!gpu.available) return gpu.error || '不可用'
  const names = (gpu.devices ?? []).filter(Boolean)
  const parts = [names.length ? names.join(' · ') : '可用']
  if (gpu.cuda) parts.push(`CUDA ${gpu.cuda}`)
  return parts.join(' · ')
})

const offlineLabel = computed(() => {
  const offline = runtime.value?.offline
  if (offline === undefined || offline === null) return '—'
  return offline ? '已启用' : '未启用'
})

/* ---------- 快捷命令 ---------- */

const groups = computed(() => [
  {
    label: 'Python 环境',
    items: [
      {
        title: '检查解释器',
        description: '查看当前 Python 路径和版本',
        command: 'which python && python -V',
      },
      {
        title: '检查关键依赖',
        description: '验证 ilbench、lerobot、torch、fastapi 可导入',
        command: `PYTHONPATH=src python -c "import ilbench, lerobot, torch, fastapi; print('依赖导入正常')"`,
      },
      {
        title: '检查 pip 依赖',
        description: '检查已安装包是否存在冲突',
        command: 'python -m pip check',
      },
      {
        title: '新建 conda 环境',
        description: '创建名为 lerobot 的 Python 3.10 环境',
        command: 'conda create -n lerobot python=3.10 -y',
      },
      {
        title: '新建 venv 环境',
        description: '在项目根目录创建 .venv 并激活',
        command: 'python -m venv .venv && source .venv/bin/activate',
      },
      {
        title: '安装项目依赖',
        description: '以可编辑模式安装当前项目',
        command: 'python -m pip install -e .',
      },
    ],
  },
  {
    label: '硬件检查',
    items: [
      {
        title: '检查 USB 设备',
        description: '列出 USB 总线上的设备',
        command: 'lsusb',
      },
      {
        title: '检查串口',
        description: '查找 ttyUSB / ttyACM 设备节点',
        command: 'ls -l /dev/ttyUSB* /dev/ttyACM* 2>/dev/null || echo "未发现串口设备"',
      },
      {
        title: '检查摄像头',
        description: '查找 /dev/video* 设备节点',
        command: 'ls -l /dev/video* 2>/dev/null || echo "未发现摄像头设备"',
      },
      {
        title: '检查 GPU',
        description: '查看 NVIDIA 显卡和驱动状态',
        command: 'nvidia-smi',
      },
      {
        title: '测试主臂',
        description: '只读打印主臂关节角度',
        command: 'PYTHONPATH=src python tests/hardware/leader_probe.py',
      },
      {
        title: '测试从臂',
        description: '只读检查从臂电机在线与位置',
        command: 'PYTHONPATH=src python tests/hardware/follower_probe.py',
      },
      {
        title: '遥操作',
        description: '只读主臂并显示拟下发动作，不连接从臂',
        command: 'PYTHONPATH=src python tests/hardware/teleop_probe.py',
      },
    ],
  },
  {
    label: '模型与底模',
    items: [
      {
        title: '检查模型目录',
        description: `扫描当前策略 ${studio.policy} 的底模路径和完整性`,
        command: `python -m ilbench.models policy=${studio.policy}`,
      },
      {
        title: 'Hugging Face 下载 SmolVLA 底模',
        description: '默认离线，需要联网时手动执行；写入 models/smolvla_base',
        command:
          'huggingface-cli download lerobot/smolvla_base --local-dir models/smolvla_base',
      },
      {
        title: 'ModelScope 下载（国内）',
        description: '从 ModelScope 拉取同一底模，适合国内网络',
        command:
          'modelscope download --model lerobot/smolvla_base --local_dir models/smolvla_base',
      },
      {
        title: '国内镜像下载',
        description: '通过 hf-mirror.com 镜像下载 Hugging Face 底模',
        command:
          'HF_ENDPOINT=https://hf-mirror.com huggingface-cli download lerobot/smolvla_base --local-dir models/smolvla_base',
      },
    ],
  },
  {
    label: '项目检查',
    items: [
      {
        title: '运行测试',
        description: '执行完整 pytest 测试集',
        command: 'PYTHONPATH=src pytest -q',
      },
      {
        title: '构建前端',
        description: '检查前端类型并构建静态资源',
        command: 'cd web && npm run build',
      },
    ],
  },
])

function execCopy(text: string): boolean {
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.style.position = 'fixed'
  area.style.top = '-1000px'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  let ok = false
  try {
    ok = document.execCommand('copy')
  } catch {
    ok = false
  }
  document.body.removeChild(area)
  return ok
}

async function copyCommand(item: { title: string; command: string }) {
  let ok = false
  try {
    await navigator.clipboard.writeText(item.command)
    ok = true
  } catch {
    ok = execCopy(item.command)
  }
  if (!ok) {
    toast.push('error', '复制失败，请手动选择命令')
    return
  }
  toast.push('ok', `已复制：${item.title}`)
}

/* ---------- 文档 ---------- */

const docFiles = ref<DocFile[]>([])
const docsStatus = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
const docsError = ref('')
const activeDoc = ref('')
const docBase = ref('')
const draft = ref('')
const docLoading = ref(false)
const docSaving = ref(false)
const docError = ref('')
const savedBackup = ref('')
const pendingDoc = ref('')
const reloadPending = ref(false)

const docDirty = computed(() => Boolean(activeDoc.value) && draft.value !== docBase.value)
const canSave = computed(
  () => docDirty.value && draft.value.length > 0 && !docSaving.value && !docLoading.value,
)

function formatBytes(size: number) {
  if (!Number.isFinite(size) || size <= 0) return '0 KB'
  const kb = size / 1024
  return kb < 1 ? `${(size / 1024).toFixed(1)} KB` : `${kb.toFixed(1)} KB`
}

async function loadDocList() {
  docsStatus.value = 'loading'
  docsError.value = ''
  try {
    const result = await listDocs()
    docFiles.value = result.files ?? []
    docsStatus.value = 'ready'
  } catch (cause) {
    docFiles.value = []
    docsStatus.value = 'error'
    docsError.value = errorMessage(cause)
    return
  }
  if (!activeDoc.value && docFiles.value.length) void openDoc(docFiles.value[0].name)
}

async function openDoc(name: string) {
  docLoading.value = true
  docError.value = ''
  try {
    const doc = await readDoc(name)
    activeDoc.value = doc.name
    docBase.value = doc.content
    draft.value = doc.content
    savedBackup.value = ''
    pendingDoc.value = ''
    reloadPending.value = false
  } catch (cause) {
    docError.value = `读取失败：${errorMessage(cause)}`
  } finally {
    docLoading.value = false
  }
}

function selectDoc(name: string) {
  if (name === activeDoc.value) return
  if (!activeDoc.value || !docDirty.value) {
    void openDoc(name)
    return
  }
  pendingDoc.value = name
}

async function saveDocFile(): Promise<boolean> {
  if (!canSave.value) return false
  docSaving.value = true
  docError.value = ''
  try {
    const result = await saveDoc(activeDoc.value, draft.value)
    docBase.value = draft.value
    savedBackup.value = result.backup
    const entry = docFiles.value.find((item) => item.name === result.name)
    if (entry) {
      entry.size = new TextEncoder().encode(draft.value).length
      entry.modified = result.modified
    }
    toast.push('ok', `已保存：${result.name}`)
    return true
  } catch (cause) {
    docError.value = `保存失败：${errorMessage(cause)}`
    return false
  } finally {
    docSaving.value = false
  }
}

async function saveAndSwitch() {
  const target = pendingDoc.value
  if (!target) return
  if (await saveDocFile()) await openDoc(target)
}

function discardAndSwitch() {
  const target = pendingDoc.value
  pendingDoc.value = ''
  if (target) void openDoc(target)
}

function cancelSwitch() {
  pendingDoc.value = ''
}

function requestReload() {
  if (!activeDoc.value || docLoading.value) return
  if (docDirty.value) {
    reloadPending.value = true
    return
  }
  void openDoc(activeDoc.value)
}

function confirmReload() {
  const name = activeDoc.value
  reloadPending.value = false
  if (name) void openDoc(name)
}

function cancelReload() {
  reloadPending.value = false
}

/* ---------- 遥操作 ---------- */

const {
  status: teleopStatus, active: teleopActive, error: teleopError, message: teleopMessage,
  unavailable, pending, holding, returning, confirmSession, canHold, canReturn, now,
  keyboardReady: teleopKeyboardReady, started, command, refresh,
} = useTeleopSession()
const metrics = computed(() => teleopStatus.value?.follow_metrics)
const teleopStep = computed(() => teleopStatus.value?.step ?? 0.02)
const MODE_LABELS: Record<TeleopMode, string> = { leader: '主臂遥操作', keyboard: '键盘遥操作', hybrid: '主臂 + 键盘夹爪' }
// 与后端 ACTION_DIM = 7 一致：6 个关节 + 夹爪。
const JOINT_ROWS = [
  { index: 0, label: '关节 1', keys: '← / →' },
  { index: 1, label: '关节 2', keys: '↑ / ↓' },
  { index: 2, label: '关节 3', keys: 'A / D' },
  { index: 3, label: '关节 4', keys: 'W / S' },
  { index: 4, label: '关节 5', keys: 'Q / E' },
  { index: 5, label: '关节 6', keys: 'Z / X' },
  { index: 6, label: '夹爪', keys: '[ / ]' },
]
const KEY_JOINTS: Record<string, [number, 1 | -1]> = {
  arrowleft: [0, -1],
  arrowright: [0, 1],
  arrowup: [1, 1],
  arrowdown: [1, -1],
  a: [2, -1],
  d: [2, 1],
  w: [3, 1],
  s: [3, -1],
  q: [4, -1],
  e: [4, 1],
  z: [5, -1],
  x: [5, 1],
  '[': [6, -1],
  ']': [6, 1],
}

const teleopPanelEl = ref<HTMLElement | null>(null)
const teleopMode = ref<TeleopMode>('leader')
const teleopConfirmed = ref(false)
const teleopDryRun = ref(true)
const teleopExecuteConfirm = ref(false)
const settingsBlocked = ref(false)
const teleopChecking = ref(false)
const teleopStarting = ref(false)
const teleopStepPending = ref(false)
let keyboardHost: HTMLElement | null = null
const hybrid = computed(() => teleopStatus.value?.mode === 'hybrid')
const teleopExecute = computed(() => !teleopDryRun.value)
const teleopNeedsExecuteConfirm = computed(
  () => teleopExecute.value && !teleopExecuteConfirm.value,
)
const canStart = computed(
  () =>
    !settingsBlocked.value && !teleopChecking.value &&
    !teleopStarting.value &&
    !!teleopStatus.value && !unavailable.value && !pending.value &&
    !teleopActive.value &&
    teleopConfirmed.value &&
    !teleopNeedsExecuteConfirm.value,
)

const teleopModeLabel = computed(() => {
  const mode = teleopStatus.value?.mode
  return mode ? MODE_LABELS[mode] : '—'
})

const teleopElapsed = computed(() => {
  const startedAt = teleopStatus.value?.started_at
  if (!teleopActive.value || !startedAt) return '—'
  return formatDuration(now.value / 1000 - startedAt)
})

const teleopLastAction = computed(() => {
  const action = teleopStatus.value?.last_action
  if (!action || !action.length) return '尚无动作'
  return action.map((value) => value.toFixed(3)).join(', ')
})

function formatDuration(seconds: number) {
  const total = Math.max(0, Math.floor(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const rest = total % 60
  const pad = (value: number) => String(value).padStart(2, '0')
  return hours > 0 ? `${hours}:${pad(minutes)}:${pad(rest)}` : `${pad(minutes)}:${pad(rest)}`
}

async function diagnoseTeleop() {
  teleopChecking.value = true
  teleopError.value = ''
  teleopMessage.value = ''
  try {
    const result = await checkTeleop(teleopMode.value)
    const text = result.checks.map(item => item.message).join('。')
    if (result.ok) teleopMessage.value = text
    else teleopError.value = text
  } catch (cause) {
    teleopError.value = errorMessage(cause)
  } finally {
    teleopChecking.value = false
  }
}

async function startSession() {
  if (!canStart.value) return
  teleopStarting.value = true
  teleopError.value = ''
  teleopMessage.value = ''
  try {
    const result = await startTeleop({
      mode: teleopMode.value,
      execute: teleopExecute.value,
      confirm: teleopConfirmed.value,
    })
    started({
      phase: result.phase,
      active: result.active,
      mode: result.mode,
      started_at: result.started_at,
      execute: result.execute,
      step: result.step,
      last_action: null,
      last_error: null,
    })
    teleopMessage.value = result.message
    toast.push('ok', result.message)
  } catch (cause) {
    teleopError.value = `启动失败：${errorMessage(cause)}`
    void refresh()
  } finally {
    teleopStarting.value = false
  }
}

async function stepJoint(index: number, direction: 1 | -1) {
  if (!teleopKeyboardReady.value || teleopStepPending.value) return
  teleopStepPending.value = true
  const session = teleopStatus.value?.started_at
  try {
    const result = await stepTeleop({ [String(index)]: direction * teleopStep.value })
    if (teleopKeyboardReady.value && teleopStatus.value && teleopStatus.value.started_at === session) {
      teleopStatus.value = { ...teleopStatus.value, last_action: result.action }
    }
  } catch (cause) {
    if (teleopKeyboardReady.value && teleopStatus.value?.started_at === session) {
      teleopError.value = `步进失败：${errorMessage(cause)}`
    }
  } finally {
    teleopStepPending.value = false
  }
}

function onKeydown(event: KeyboardEvent) {
  // 面板聚焦时才监听；在输入框里打字不触发步进。
  const target = event.target as HTMLElement | null
  if (target?.closest('input, textarea, select')) return
  if (event.ctrlKey || event.metaKey || event.altKey || event.repeat) return
  const key = event.key.toLowerCase()
  const mapped = KEY_JOINTS[hybrid.value && key === 'o' ? '[' : hybrid.value && key === 'c' ? ']' : key]
  if (hybrid.value && mapped?.[0] !== 6) return
  if (!mapped) return
  event.preventDefault()
  void stepJoint(mapped[0], mapped[1])
}

function attachKeyboard() {
  const element = teleopPanelEl.value
  if (!teleopKeyboardReady.value || !element || keyboardHost === element) return
  detachKeyboard()
  element.addEventListener('keydown', onKeydown)
  keyboardHost = element
}

function detachKeyboard() {
  keyboardHost?.removeEventListener('keydown', onKeydown)
  keyboardHost = null
}

watch(teleopActive, (active) => {
  if (!active) {
    teleopConfirmed.value = false
    teleopDryRun.value = true
    teleopExecuteConfirm.value = false
  }
})

watch(
  teleopDryRun,
  (dryRun) => {
    if (dryRun) teleopExecuteConfirm.value = false
  },
)

watch(
  teleopKeyboardReady,
  (ready) => {
    if (ready) {
      attachKeyboard()
      teleopPanelEl.value?.focus({ preventScroll: true })
    }
    else detachKeyboard()
  },
  { flush: 'post' },
)

onMounted(() => {
  if (studio.runtimeStatus === 'idle') void studio.loadRuntime()
  void loadDocList()
  attachKeyboard()
})

onBeforeUnmount(() => {
  detachKeyboard()
})
</script>

<template>
  <PageHeader
    title="环境准备"
    description="检查 Python 环境、依赖、串口、相机和文档，先演练遥操作，确认无误后再开始采集。"
  >
    <template #actions>
      <RouterLink to="/record" class="btn ghost">下一步：数据采集</RouterLink>
    </template>
  </PageHeader>

  <section class="panel runtime-panel">
    <header class="panel-head">
      <span class="panel-title">运行时 / 硬件信息</span>
      <div class="runtime-head-actions">
        <button
          class="btn ghost collapse-toggle"
          type="button"
          :aria-expanded="runtimeOpen"
          @click="runtimeOpen = !runtimeOpen"
        >
          <svg
            class="chevron"
            :class="{ folded: !runtimeOpen }"
            width="12"
            height="12"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <path d="m6 9 6 6 6-6" />
          </svg>
          {{ runtimeOpen ? '收起' : '展开' }}
        </button>
        <span class="mono muted">GET /api/runtime</span>
        <button
          class="btn ghost"
          type="button"
          :disabled="studio.runtimeStatus === 'loading'"
          @click="studio.loadRuntime()"
        >
          {{ studio.runtimeStatus === 'loading' ? '读取中…' : '刷新' }}
        </button>
      </div>
    </header>
    <div v-if="runtimeOpen" class="panel-body">
      <p v-if="studio.runtimeStatus === 'unavailable'" class="note">
        {{ studio.runtimeError }}，运行时信息暂不可用。下方快捷命令可直接复制到终端执行。
      </p>
      <p v-else-if="studio.runtimeStatus === 'error'" class="note error-text">
        读取运行时信息失败：{{ studio.runtimeError }}
      </p>
      <p v-else-if="!runtime" class="note">正在读取服务端运行时信息…</p>
      <div v-else class="runtime-body">
        <div class="runtime-facts">
          <div class="fact">
            <span class="fact-label">解释器</span>
            <b class="fact-value mono">{{ interpreter }}</b>
          </div>
          <div class="fact">
            <span class="fact-label">Python 版本</span>
            <b class="fact-value mono">{{ pythonVersion }}</b>
          </div>
          <div class="fact">
            <span class="fact-label">项目根</span>
            <b class="fact-value mono">{{ runtime.project_root || '—' }}</b>
          </div>
          <div class="fact">
            <span class="fact-label">离线模式</span>
            <b class="fact-value">{{ offlineLabel }}</b>
          </div>
          <div class="fact wide">
            <span class="fact-label">GPU</span>
            <b class="fact-value">{{ gpuSummary }}</b>
          </div>
        </div>

        <div class="runtime-group">
          <span class="group-label">关键包</span>
          <div v-if="packages.length" class="chips">
            <span
              v-for="item in packages"
              :key="item.name"
              class="chip"
              :data-ok="item.installed !== false"
            >
              {{ item.name }}
              <template v-if="item.version">{{ item.version }}</template>
              <template v-else>未安装</template>
            </span>
          </div>
          <span v-else class="note">服务端未返回包信息</span>
        </div>

        <div class="runtime-group">
          <span class="group-label">串口</span>
          <div v-if="ports.length" class="chips">
            <span
              v-for="port in ports"
              :key="port.path"
              class="chip"
              :data-ok="port.exists"
              :title="port.target || port.name || port.path"
            >
              {{ port.name || port.path }}
            </span>
          </div>
          <span v-else class="note">未发现串口设备</span>
        </div>

        <div class="runtime-group">
          <span class="group-label">相机</span>
          <div v-if="cameras.length" class="chips">
            <span
              v-for="camera in cameras"
              :key="camera.name || String(camera.device)"
              class="chip"
              :data-ok="camera.exists !== false"
            >
              {{ camera.name || camera.device }}
              <template v-if="camera.width && camera.height">
                {{ camera.width }}×{{ camera.height }}
              </template>
            </span>
          </div>
          <span v-else class="note">未发现相机设备</span>
        </div>
      </div>
    </div>
  </section>

  <div class="setup-layout">
    <section class="panel doc-panel">
      <header class="panel-head">
        <span class="panel-title">文档</span>
        <span class="mono muted">
          {{ docFiles.length ? `docs/ · ${docFiles.length} 个文档` : 'docs/' }}
        </span>
      </header>

      <div class="doc-layout">
        <aside class="doc-list">
          <p v-if="docsStatus === 'loading' && !docFiles.length" class="note">正在读取 docs/…</p>
          <div v-else-if="docsStatus === 'error'" class="doc-empty">
            <strong>读取文档列表失败</strong>
            <span class="note">{{ docsError }}</span>
            <button class="btn ghost" type="button" @click="loadDocList">重试</button>
          </div>
          <div v-else-if="!docFiles.length" class="doc-empty">
            <strong>没有可编辑的文档</strong>
            <span class="note">docs/ 目录下没有 Markdown 文件，先新增一个 .md 再回来编辑。</span>
          </div>
          <button
            v-for="file in docFiles"
            :key="file.name"
            class="doc-item"
            :class="{ active: file.name === activeDoc }"
            type="button"
            @click="selectDoc(file.name)"
          >
            <span class="doc-name">{{ file.name }}</span>
            <span class="doc-meta mono">{{ formatBytes(file.size) }}</span>
          </button>
        </aside>

        <div class="doc-editor">
          <div class="doc-toolbar">
            <span class="doc-title">
              {{ activeDoc || '选择左侧文档' }}
              <span v-if="docDirty" class="tag" data-kind="policy">已修改</span>
            </span>
            <div class="doc-toolbar-actions">
              <button
                class="btn ghost"
                type="button"
                :disabled="!activeDoc || docLoading"
                @click="requestReload"
              >
                重新加载
              </button>
              <button class="btn primary" type="button" :disabled="!canSave" @click="saveDocFile">
                {{ docSaving ? '保存中…' : '保存' }}
              </button>
            </div>
          </div>

          <div v-if="pendingDoc" class="inline-confirm">
            <span>「{{ activeDoc }}」有未保存的修改，切换前要保存吗？</span>
            <div class="inline-actions">
              <button class="btn" type="button" :disabled="docSaving" @click="saveAndSwitch">
                保存并切换
              </button>
              <button class="btn ghost" type="button" @click="discardAndSwitch">放弃修改</button>
              <button class="btn ghost" type="button" @click="cancelSwitch">取消</button>
            </div>
          </div>

          <div v-else-if="reloadPending" class="inline-confirm">
            <span>重新加载会丢弃本地修改，确认继续？</span>
            <div class="inline-actions">
              <button class="btn" type="button" @click="confirmReload">丢弃并重新加载</button>
              <button class="btn ghost" type="button" @click="cancelReload">取消</button>
            </div>
          </div>

          <p v-if="docError" class="error-text">{{ docError }}</p>
          <p v-if="savedBackup" class="note">
            已备份到 <b class="mono">{{ savedBackup }}</b>
          </p>

          <textarea
            v-model="draft"
            class="doc-textarea"
            spellcheck="false"
            :disabled="!activeDoc || docLoading"
            :placeholder="activeDoc ? '编辑 Markdown 内容' : '选择左侧文档后在这里编辑'"
          ></textarea>
        </div>
      </div>
    </section>

    <aside class="wide-aside">
      <section ref="teleopPanelEl" class="panel teleop-panel" tabindex="0">
        <header class="panel-head">
          <span class="panel-title">遥操作</span>
          <div class="teleop-head-tags">
            <span v-if="teleopActive" class="tag" :data-kind="teleopStatus?.execute ? 'policy' : 'shared'">
              {{ teleopStatus?.execute ? '真机执行' : '演练' }}
            </span>
          </div>
        </header>

        <div class="panel-body teleop-body">
          <template v-if="!teleopActive">
            <div class="teleop-form">
              <span class="group-label">模式</span>
              <label class="check-row">
                <input v-model="teleopMode" type="radio" value="leader" :disabled="teleopStarting || teleopChecking" />
                <span>主臂遥操作</span>
              </label>
              <label class="check-row">
                <input v-model="teleopMode" type="radio" value="hybrid" :disabled="teleopStarting || teleopChecking" />
                <span>自定义（主臂 + 键盘夹爪）</span>
              </label>
              <label class="check-row">
                <input
                  v-model="teleopMode"
                  type="radio"
                  value="keyboard"
                  :disabled="teleopStarting || teleopChecking"
                />
                <span>键盘遥操作</span>
              </label>
            </div>

            <p v-if="teleopMode !== 'keyboard'" class="note">
              六轴绝对跟随。请先对齐两臂，点「只读检查连接」核对角差。启动后从臂会主动对齐主臂，即使主臂静止也可能移动。轻微越界时目标限制在行程内，超出容差或角差过大会禁止启动。
            </p>
            <p v-if="teleopMode === 'hybrid'" class="note">
              主臂仅读取 1–6 号关节，跳过 7 号电机。按 O 张开一步，按 C 闭合一步。
            </p>
            <TeleopSettings :disabled="teleopStarting || teleopChecking || unavailable"
              @blocked="settingsBlocked = $event"
              @saved="teleopConfirmed = false; teleopExecuteConfirm = false; teleopMessage = ''; teleopError = ''" />
            <div class="safety-line teleop-safety">
              <label class="check-row">
                <input v-model="teleopConfirmed" type="checkbox" :disabled="teleopStarting || teleopChecking" />
                <span>我已确认现场安全、急停可用</span>
              </label>
              <label class="check-row">
                <input v-model="teleopDryRun" type="checkbox" :disabled="teleopStarting || teleopChecking" />
                <span>演练（不下发电机）</span>
              </label>
            </div>

            <div v-if="teleopNeedsExecuteConfirm" class="inline-confirm">
              <span>真机启动时从臂会使能，夹爪会自动回零。<template v-if="teleopMode !== 'keyboard'">六轴会主动对齐主臂，请保持主臂静止。</template>请确认夹爪和机械臂周围无人、无障碍物。</span>
              <div class="inline-actions">
                <button class="btn danger" type="button" @click="teleopExecuteConfirm = true">
                  确认要驱动真实机械臂
                </button>
                <button class="btn ghost" type="button" @click="teleopDryRun = true">保持演练</button>
              </div>
            </div>
          </template>

          <div v-if="unavailable" class="inline-confirm" role="alert">
            无法确认设备状态。请现场核实从臂是否仍在使能，必要时使用硬件急停。
          </div>
          <div v-else-if="pending" class="teleop-facts" role="status">
            <strong v-if="pending === 'return'">已请求回零，从臂可能正在移动。请远离回程路径。</strong>
            <strong v-else-if="pending === 'hold'">等待从臂确认位置保持，请勿移动主臂。</strong>
            <strong v-else>正在停止，请现场确认从臂状态。</strong>
          </div>
          <div v-else-if="holding || returning" class="teleop-facts" role="status">
            <strong>{{ returning ? '正在回零' : '已解除跟随 · 从臂保持当前位置' }}</strong>
            <span v-if="returning">六轴向机械零位移动，夹爪保持当前开度。到位后将尝试失能。</span>
            <span v-else>从臂仍在使能，主臂与键盘已停止控制。请留在现场，回零前确认整个路径安全。</span>
          </div>

          <div class="teleop-actions">
            <button v-if="canHold" class="btn" type="button" :disabled="!!pending" @click="command('hold')">
              {{ pending === 'hold' ? '正在解除跟随…' : '解除跟随并保持' }}
            </button>
            <button v-if="canReturn && confirmSession === null" class="btn" type="button"
              :disabled="!!pending" @click="confirmSession = teleopStatus?.started_at ?? null">
              {{ pending === 'return' ? '正在请求回零…' : '回零并失能' }}
            </button>
            <button v-if="!teleopActive" class="btn" type="button"
              :disabled="teleopStarting || teleopChecking || settingsBlocked" @click="diagnoseTeleop">
              {{ teleopChecking ? '检查中…' : '只读检查连接' }}
            </button>
            <button
              v-if="!teleopActive"
              class="btn"
              :class="teleopExecute ? 'danger' : 'primary'"
              type="button"
              :disabled="!canStart"
              @click="startSession"
            >
              {{ teleopStarting ? '启动中…' : `开始${teleopExecute ? '（真机）' : '（演练）'}` }}
            </button>
            <button
              v-else
              class="btn danger"
              type="button"
              :disabled="pending === 'stop'"
              @click="command('stop')"
            >
              {{ pending === 'stop' ? '停止中…' : teleopStatus?.execute ? '立即停止并失能' : '停止遥操作' }}
            </button>
            <span class="form-message">{{ teleopMessage }}</span>
          </div>

          <div v-if="canReturn && confirmSession !== null" class="inline-confirm" role="group" aria-label="确认回零">
            <span>从臂将移动到六轴 0 rad，夹爪开度保持到失能。请确认回程无人、无障碍，失能后手臂和负载有支撑。</span>
            <div class="inline-actions">
              <button type="button" class="btn ghost" @click="confirmSession = null">取消，继续保持</button>
              <button type="button" class="btn danger" :disabled="!!pending" @click="command('return')">
                确认路径安全，开始回零
              </button>
            </div>
          </div>
          <p v-if="teleopActive && teleopStatus?.execute" class="note">
            立即停止会跳过回零并尝试失能，机械臂可能下坠。遇险请使用硬件急停。
          </p>
          <dl v-if="teleopActive" class="teleop-facts">
            <div class="teleop-fact">
              <dt>模式</dt>
              <dd>{{ teleopModeLabel }} · {{ teleopStatus?.execute ? '真机执行' : '演练' }}</dd>
            </div>
            <div class="teleop-fact">
              <dt>已运行</dt>
              <dd class="mono">{{ teleopElapsed }}</dd>
            </div>
            <div class="teleop-fact">
              <dt>上次动作</dt>
              <dd class="mono">{{ teleopLastAction }}</dd>
            </div>
          </dl>

          <details v-if="metrics" class="follow-metrics">
            <summary>{{ teleopStatus?.phase === 'following' ? '跟随监测' : '上次跟随' }} · {{ metrics.hz }} Hz · 单步限幅 {{ metrics.step_clips.reduce((a, b) => a + b, 0) }} 轴次</summary>
            <p class="note">最近 {{ metrics.frames }} 帧平均读取 {{ metrics.read_ms }} ms，计算及发送 {{ metrics.send_ms }} ms，主臂重试 {{ metrics.retries }} 次。</p>
            <table>
              <thead><tr><th>轴</th><th>峰值误差<br>rad</th><th>峰值速度<br>rad/s</th><th>单步<br>限幅</th><th>行程<br>限幅</th></tr></thead>
              <tbody>
                <tr v-for="(value, i) in metrics.peak_error_rad" :key="i">
                  <td>J{{ i + 1 }}</td><td>{{ value }}</td><td>{{ metrics.peak_speed_rad_s[i] }}</td>
                  <td>{{ metrics.step_clips[i] }}</td><td>{{ metrics.travel_clips[i] }}</td>
                </tr>
              </tbody>
            </table>
          </details>
          <p v-if="teleopStatus?.last_error" class="error-text">
            {{ teleopStatus.last_error }}
          </p>

          <div v-if="teleopKeyboardReady" class="joint-grid">
            <span class="group-label">步进（每步 {{ teleopStep }}，面板聚焦时可用快捷键）</span>
            <div v-for="row in (hybrid ? JOINT_ROWS.slice(-1) : JOINT_ROWS)" :key="row.index" class="joint-row">
              <span class="joint-name">
                {{ row.label }}
                <span class="joint-keys mono">{{ hybrid ? 'O / C' : row.keys }}</span>
              </span>
              <div class="joint-buttons">
                <button
                  class="btn ghost"
                  type="button"
                  :disabled="teleopStepPending"
                  @click="stepJoint(row.index, -1)"
                >
                  {{ hybrid ? '张开一步' : '−' }}
                </button>
                <button
                  class="btn ghost"
                  type="button"
                  :disabled="teleopStepPending"
                  @click="stepJoint(row.index, 1)"
                >
                  {{ hybrid ? '闭合一步' : '+' }}
                </button>
              </div>
            </div>
          </div>

          <p v-if="teleopError" class="error-text">{{ teleopError }}</p>
        </div>
      </section>

      <section class="panel">
        <header class="panel-head">
          <span class="panel-title">快捷命令</span>
          <span class="mono muted">点击复制</span>
        </header>
        <div class="panel-body quick-body">
          <div v-for="group in groups" :key="group.label" class="quick-group">
            <span class="quick-label">{{ group.label }}</span>
            <button
              v-for="item in group.items"
              :key="item.title"
              class="quick-item"
              type="button"
              :title="item.command"
              @click="copyCommand(item)"
            >
              <span class="quick-hint">点击复制</span>
              <span class="quick-info">
                <span class="quick-title">{{ item.title }}</span>
                <span class="quick-desc">{{ item.description }}</span>
                <code class="quick-code">{{ item.command }}</code>
              </span>
            </button>
          </div>
        </div>
      </section>
    </aside>
  </div>
</template>

<style scoped>
.follow-metrics { overflow-x: auto; }
.follow-metrics summary { cursor: pointer; }
.follow-metrics table { width: 100%; text-align: right; font-variant-numeric: tabular-nums; }
.follow-metrics th { text-align: right; }
.runtime-panel {
  margin-bottom: 20px;
}

.runtime-head-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.runtime-head-actions .btn {
  min-height: 28px;
  padding: 5px 10px;
  font-size: 11.5px;
}

.collapse-toggle .chevron {
  transition: transform 160ms ease;
}

.collapse-toggle .chevron.folded {
  transform: rotate(-90deg);
}

.runtime-body {
  display: grid;
  gap: 16px;
}

.runtime-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 20px;
}

.fact {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.fact.wide {
  grid-column: 1 / -1;
}

.fact-label {
  color: var(--muted);
  font-size: 11px;
}

.fact-value {
  overflow-wrap: anywhere;
  font-size: 12.5px;
  font-weight: 540;
}

.runtime-group {
  display: grid;
  gap: 6px;
}

.group-label {
  color: var(--muted);
  font-size: 11px;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  padding: 3px 8px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--bone);
  color: var(--ink-soft);
  font-family: var(--font-mono);
  font-size: 11px;
  line-height: 1.5;
}

.chip[data-ok='true'] {
  border-color: color-mix(in srgb, var(--sage) 34%, var(--line));
  background: var(--sage-soft);
  color: var(--sage);
}

.chip[data-ok='false'] {
  border-color: #d9b9b0;
  background: var(--danger-soft);
  color: var(--danger);
}

.setup-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) minmax(320px, 0.9fr);
  gap: 20px;
  align-items: start;
}

/* 文档 */

.doc-layout {
  display: grid;
  grid-template-columns: 196px minmax(0, 1fr);
  min-height: 560px;
}

.doc-list {
  display: grid;
  align-content: start;
  gap: 4px;
  max-height: 680px;
  padding: 10px;
  overflow-y: auto;
  border-right: 1px solid var(--line);
}

.doc-empty {
  display: grid;
  justify-items: start;
  gap: 6px;
  padding: 12px 6px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.5;
}

.doc-empty strong {
  color: var(--ink-soft);
  font-size: 12.5px;
  font-weight: 560;
}

.doc-empty .btn {
  min-height: 26px;
  padding: 4px 9px;
  font-size: 11.5px;
}

.doc-item {
  display: grid;
  gap: 1px;
  padding: 7px 9px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background 150ms ease, border-color 150ms ease;
}

.doc-item:hover {
  border-color: var(--line);
  background: var(--bone);
}

.doc-item.active {
  border-color: var(--line-strong);
  background: var(--bone);
  box-shadow: inset 2px 0 var(--clay);
}

.doc-name {
  overflow-wrap: anywhere;
  font-size: 12px;
  font-weight: 540;
}

.doc-meta {
  color: var(--muted);
  font-size: 10.5px;
}

.doc-editor {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  padding: 12px;
}

.doc-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.doc-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  overflow-wrap: anywhere;
  font-size: 12.5px;
  font-weight: 560;
}

.doc-toolbar-actions {
  display: flex;
  flex-shrink: 0;
  gap: 6px;
}

.doc-toolbar-actions .btn,
.inline-confirm .btn {
  min-height: 28px;
  padding: 5px 10px;
  font-size: 11.5px;
}

.inline-confirm {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 9px 12px;
  border: 1px solid #d9b9b0;
  border-radius: var(--radius-sm);
  background: var(--danger-soft);
  color: var(--ink-soft);
  font-size: 12px;
  line-height: 1.5;
}

.inline-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-left: auto;
}

.doc-textarea {
  flex: 1;
  min-height: 420px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--bone);
  color: var(--ink);
  font-family: var(--font-mono);
  font-size: 11.5px;
  line-height: 1.65;
  resize: vertical;
}

.doc-textarea:focus {
  border-color: var(--clay);
  background: var(--paper);
  outline: none;
}

.doc-textarea:disabled {
  color: var(--muted);
}

/* 遥操作 */

.teleop-head-tags {
  display: flex;
  gap: 6px;
}

.teleop-body {
  display: grid;
  gap: 12px;
}

.teleop-form {
  display: grid;
  gap: 7px;
}

.teleop-safety {
  display: grid;
  gap: 8px;
  margin-top: 0;
}

.teleop-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.teleop-actions .form-message {
  margin-right: 0;
}

.teleop-facts {
  display: grid;
  gap: 5px;
  margin: 0;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--bone);
}

.teleop-fact {
  display: grid;
  grid-template-columns: 60px minmax(0, 1fr);
  gap: 8px;
  align-items: baseline;
}

.teleop-fact dt {
  color: var(--muted);
  font-size: 11px;
}

.teleop-fact dd {
  margin: 0;
  overflow-wrap: anywhere;
  font-size: 11.5px;
}

.joint-grid {
  display: grid;
  gap: 4px;
}

.joint-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 3px 0;
  border-bottom: 1px solid var(--line);
}

.joint-row:last-child {
  border-bottom: 0;
}

.joint-name {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  font-size: 11.5px;
}

.joint-keys {
  color: var(--muted);
  font-size: 10px;
}

.joint-buttons {
  display: flex;
  gap: 4px;
}

.joint-buttons .btn {
  min-width: 30px;
  min-height: 26px;
  padding: 3px 8px;
  font-size: 12px;
}

/* 快捷命令 */

.quick-body {
  max-height: 620px;
  overflow-y: auto;
}

.quick-group {
  display: grid;
  gap: 8px;
}

.quick-group + .quick-group {
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}

.quick-label {
  display: block;
  color: var(--muted);
  font-size: 11px;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.quick-item {
  position: relative;
  display: block;
  width: 100%;
  padding: 10px 11px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--paper);
  text-align: left;
  cursor: pointer;
  transition: background 150ms ease, border-color 150ms ease;
}

.quick-item:hover {
  border-color: var(--line-strong);
  background: var(--bone);
}

.quick-item:active {
  background: var(--bone-deep);
}

.quick-hint {
  position: absolute;
  top: 9px;
  right: 10px;
  color: var(--muted);
  font-size: 10px;
  opacity: 0.6;
}

.quick-info {
  display: grid;
  gap: 3px;
  min-width: 0;
}

.quick-title {
  padding-right: 56px;
  font-size: 12.5px;
  font-weight: 580;
}

.quick-desc {
  color: var(--muted);
  font-size: 11px;
  line-height: 1.5;
}

.quick-code {
  display: block;
  margin-top: 2px;
  padding: 5px 7px;
  overflow-x: auto;
  border-radius: 5px;
  background: var(--bone);
  color: var(--ink-soft);
  font-family: var(--font-mono);
  font-size: 10.5px;
  white-space: nowrap;
}

.quick-item:hover .quick-code {
  background: var(--paper);
}

@media (max-width: 1080px) {
  .setup-layout {
    grid-template-columns: 1fr;
  }

  .doc-layout {
    grid-template-columns: 1fr;
  }

  .doc-list {
    max-height: 220px;
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }
}
</style>
