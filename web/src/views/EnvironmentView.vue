<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import ArmReturnControls from '../components/ArmReturnControls.vue'
import DocReader from '../components/DocReader.vue'
import FoldPanel from '../components/FoldPanel.vue'
import TeleopSettings from '../components/TeleopSettings.vue'
import PageHeader from '../components/PageHeader.vue'
import SubNav from '../components/SubNav.vue'
import { subCollapsed, type SubNavItem } from '../lib/subnav'
import { listDocs, readDoc, saveDoc } from '../api/docs'
import { checkTeleop, startTeleop, stepTeleop } from '../api/teleop'
import type { DocFile } from '../api/types/docs'
import type { TeleopMode } from '../api/types/teleop'
import { useTeleopSession } from '../composables/useTeleopSession'
import { useToast } from '../composables/useToast'
import { errorMessage } from '../lib/format'
import { KEY_JOINTS } from '../lib/teleopKeys'
import { useStudio } from '../stores/studio'

const toast = useToast()
const studio = useStudio()

/* ---------- 运行时 / 硬件信息 ---------- */

const route = useRoute()
const router = useRouter()
const sections = [
  { key: 'runtime', label: '环境与硬件', icon: 'monitor', detail: '检查运行环境、绑定解释器和扫描设备。' },
  { key: 'docs', label: '文档', icon: 'jobs', detail: '阅读与编辑项目文档。' },
  { key: 'teleop', label: '遥操作', icon: 'config', detail: '先演练再执行。真机会话请先安全停止，再离开此页。' },
  { key: 'commands', label: '快捷命令', icon: 'terminal', detail: '复制安装、启动与检查命令到终端。' },
]
const current = computed(() => sections.find(item => item.key === route.query.section))
const section = computed(() => current.value?.key)
const showRuntime = computed(() => section.value === 'runtime' || (!section.value && !subCollapsed.value))

function sectionRoute(key: string) {
  return { path: '/setup', query: section.value === key ? {} : { section: key } }
}
const filesOpen = ref(true)
const editing = ref(false)

const runtime = computed(() => studio.runtime)
const bindingSummary = computed(() => {
  const binding = runtime.value?.binding
  if (binding) return binding.matches ? binding.kind + ' · 已绑定' : '需要重新绑定'
  return runtime.value?.python?.version ? 'Python ' + runtime.value.python.version : '环境检查与扫描'
})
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

// 与 docs/ENVIRONMENT.md 保持一致。离线时也能查看命令，不执行文档内容。
const groups = [
  {
    label: '环境与依赖',
    items: [
      { title: '创建 Conda 环境', command: 'conda create -n lerobot python=3.12 pip -y' },
      { title: '激活环境', command: 'conda activate lerobot' },
      { title: 'Studio 与测试', command: "python -m pip install -e '.[server,test]' packaging" },
      { title: '采集与训练', command: "python -m pip install -e '.[robot]' 'lerobot[hardware,training]==0.6.0'" },
      { title: 'SmolVLA', command: "python -m pip install 'lerobot[smolvla]==0.6.0'" },
      { title: 'π0.5', command: "python -m pip install 'lerobot[pi]==0.6.0'" },
      { title: '独立策略服务', command: "python -m pip install -e '.[inference]'" },
    ],
  },
  {
    label: '前端与启动',
    items: [
      { title: '安装与构建', command: 'cd web && npm ci && npm run build && cd ..' },
      { title: '启动 Studio', command: 'ilbench-studio' },
    ],
  },
  {
    label: '检查当前环境',
    items: [
      { title: '基础环境', command: 'python scripts/check_env.py' },
      { title: '前端、采集与测试', command: 'python scripts/check_env.py --web --robot --test' },
      { title: 'SmolVLA 检查', command: 'python scripts/check_env.py --policy smolvla' },
      { title: '依赖冲突', command: 'python -m pip check' },
      { title: 'GPU 支持', command: 'python -c "import torch; print(torch.__version__, torch.cuda.is_available())"' },
    ],
  },
]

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

const commandCount = groups.reduce((count, group) => count + group.items.length, 0)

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
  if (!activeDoc.value && docFiles.value.length) void openDoc(docFiles.value.find(file => file.name === 'ENVIRONMENT.md')?.name ?? docFiles.value[0].name)
}

async function openDoc(name: string) {
  docLoading.value = true
  docError.value = ''
  try {
    const doc = await readDoc(name)
    editing.value = false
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
  if (docLoading.value || docSaving.value || !docFiles.value.some(file => file.name === name)) return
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
  if (section.value !== 'teleop' || !teleopKeyboardReady.value || teleopStepPending.value) return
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

watch([section, teleopKeyboardReady], ([page, ready]) => {
  if (page === 'teleop' && ready) {
    attachKeyboard()
    teleopPanelEl.value?.focus({ preventScroll: true })
  } else detachKeyboard()
}, { flush: 'post' })

watch(section, page => {
  if (page === 'docs' && docsStatus.value === 'idle') void loadDocList()
  if (page === 'teleop') void refresh()
}, { immediate: true })

async function leaveSection() {
  if (section.value !== 'teleop') return true
  if (teleopStarting.value || pending.value === 'stop') {
    toast.push('info', '请等待遥操作状态确认后再离开。')
    return false
  }
  if (teleopActive.value) {
    // 真机立即失能有下坠风险，导航不能代替操作员决定回零或急停。
    if (teleopStatus.value?.execute !== false) {
      toast.push('error', '请先安全结束真机会话并确认失能，再离开遥操作。')
      return false
    }
    await command('stop')
    if (teleopActive.value || unavailable.value) {
      toast.push('error', '尚未确认停止，请核实设备状态。')
      return false
    }
  }
  detachKeyboard()
  teleopConfirmed.value = false
  teleopDryRun.value = true
  teleopExecuteConfirm.value = false
  confirmSession.value = null
  return true
}

onBeforeRouteUpdate(to => to.query.section === section.value || leaveSection())
onBeforeRouteLeave(() => {
  if (docSaving.value) {
    toast.push('info', '请等待文档保存完成。')
    return false
  }
  if (docDirty.value && !window.confirm('文档有未保存的修改，确定放弃并离开？')) return false
  return leaveSection()
})

function guardUnload(event: BeforeUnloadEvent) {
  if (docDirty.value || docSaving.value || (section.value === 'teleop' && (teleopStarting.value || teleopActive.value))) {
    event.preventDefault()
    event.returnValue = ''
  }
}

onMounted(() => {
  if (studio.runtimeStatus === 'idle') void studio.loadRuntime()
  window.addEventListener('beforeunload', guardUnload)
})

onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', guardUnload)
  detachKeyboard()
})

const setupItems = computed<SubNavItem[]>(() => {
  const summaries: Record<string, string> = {
    runtime: bindingSummary.value,
    docs: docDirty.value ? '草稿未保存' : docsStatus.value === 'ready' ? docFiles.value.length + ' 份文档' : '阅读与编辑',
    teleop: teleopActive.value ? '会话中' : '演练与控制',
    commands: commandCount + ' 条命令',
  }
  return sections.map<SubNavItem>(item => ({
    title: item.label,
    summary: summaries[item.key],
    icon: item.icon,
    group: item.key === 'runtime' ? '参数' : '功能',
    active: item.key === (section.value ?? 'runtime'),
    action: () => router.push({ path: '/setup', query: { section: item.key } }),
  }))
})
</script>

<template>
  <SubNav :items="setupItems" />
  <PageHeader title="环境准备" :description="current?.detail || '检查运行环境与硬件，按需阅读文档或进行遥操作。'">
    <template #actions>
      <RouterLink to="/record" class="btn ghost">下一步：数据采集</RouterLink>
      <button v-if="showRuntime" class="btn primary" type="button"
        :disabled="studio.runtimeStatus === 'loading'" @click="studio.loadRuntime('scan')">
        {{ studio.runtimeStatus === 'loading' ? '读取中…' : '手动扫描' }}
      </button>
    </template>
  </PageHeader>

  <nav v-if="subCollapsed" aria-label="环境准备项目" class="setup-index">
    <RouterLink v-for="(item, index) in sections" :key="item.key"
      :to="sectionRoute(item.key)"
      :aria-expanded="section === item.key" aria-controls="setup-content" :title="item.detail"
      class="panel setup-link" :aria-label="item.label">
      <AppIcon :name="item.icon" :size="20" />
      <span class="setup-label">
        <span class="panel-title">{{ item.label }}</span>
        <small>{{ setupItems[index].summary }}</small>
      </span>
      <AppIcon name="chevron" class="next" />
    </RouterLink>
  </nav>

  <div id="setup-content">
  <section v-if="showRuntime" class="panel diagnostics">
      <div class="panel-body">
        <h2 class="panel-title">环境信息</h2>
        <p v-if="studio.runtimeStatus === 'unavailable'" class="note">
          {{ studio.runtimeError }}，运行时信息暂不可用。快捷命令页可直接复制到终端执行。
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
          </div>
          <div class="runtime-group">
            <span class="group-label">当前绑定</span>
            <div v-if="runtime.binding" class="fact-value">
              {{ runtime.binding.kind }} · {{ runtime.binding.prefix }}
              <span v-if="!runtime.binding.matches" class="error-text">与当前解释器不一致</span>
            </div>
            <span v-else class="note">未绑定，请用 Conda 或 venv 启动 Studio。</span>
            <button v-if="!runtime.binding?.matches" class="btn ghost" type="button" :disabled="studio.runtimeStatus === 'loading'"
              @click="studio.loadRuntime('bind')">绑定当前环境</button>
          </div>
          <div v-if="runtime.checks" class="runtime-group">
            <span class="group-label" role="status">{{ runtime.checks.ok ? '环境检查通过' : '环境有待处理项' }}</span>
            <pre class="check-log">{{ runtime.checks.lines.join('\n') }}</pre>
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
        </div>
      </div>
      <div class="panel-body runtime-body">
        <h2 class="panel-title">硬件信息</h2>
        <span class="note">串口与相机为可选设备，仅在连接真机时需要。</span>
        <span v-if="runtime?.checked_at" class="note">上次扫描 {{ new Date(runtime.checked_at).toLocaleString() }}</span>
        <span v-if="!runtime" class="note">{{ studio.runtimeError || '读取中…' }}</span>
        <div class="fact">
          <span class="fact-label">GPU</span>
          <b class="fact-value">{{ gpuSummary }}</b>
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
  </section>

  <div v-else-if="section === 'docs'" class="docs-page">
    <FoldPanel v-model:open="filesOpen" title="文件列表" class="files-panel">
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
            :disabled="docLoading || docSaving"
            :class="{ active: file.name === activeDoc }"
            type="button"
            @click="selectDoc(file.name)"
          >
            <span class="doc-name">{{ file.name }}</span>
            <span class="doc-meta mono">{{ formatBytes(file.size) }}</span>
          </button>
        </aside>
    </FoldPanel>
    <section class="panel doc-panel">
        <div class="doc-editor">
          <div class="doc-toolbar">
            <span class="doc-title">
              {{ activeDoc || '选择左侧文档' }}
              <span v-if="docDirty" class="tag" data-kind="policy">已修改</span>
            </span>
            <div class="doc-toolbar-actions">
              <button class="btn ghost" type="button" :disabled="!activeDoc || docLoading || docSaving" @click="editing = !editing">
                {{ editing ? '阅读' : '编辑' }}
              </button>
              <button
                class="btn ghost"
                type="button"
                :disabled="!activeDoc || docLoading || docSaving"
                @click="requestReload"
              >
                重新加载
              </button>
              <button v-if="editing || docDirty" class="btn primary" type="button" :disabled="!canSave" @click="saveDocFile">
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

          <DocReader v-if="!editing" :key="activeDoc" :source="draft" @follow="selectDoc" />
          <textarea v-else
            v-model="draft"
            class="doc-textarea"
            spellcheck="false"
            :disabled="!activeDoc || docLoading || docSaving"
            :placeholder="activeDoc ? '编辑 Markdown 内容' : '选择左侧文档后在这里编辑'"
          ></textarea>
        </div>
    </section>
  </div>

      <section v-else-if="section === 'teleop'" ref="teleopPanelEl" class="panel teleop-panel" tabindex="0">
        <header class="panel-head">
          <span class="panel-title">遥操作</span>
          <div class="teleop-head-tags">
            <span v-if="teleopActive" class="tag" :data-kind="teleopStatus?.execute ? 'policy' : 'shared'">
              {{ teleopStatus?.execute ? '真机执行' : '演练' }}
            </span>
          </div>
        </header>

        <div class="panel-body teleop-body">
          <div v-if="!teleopActive" class="teleop-options">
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
          </div>
          <div class="teleop-controls">
          <template v-if="!teleopActive">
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
            <strong v-else-if="pending === 'cancel'">等待从臂重新保持，请远离回程路径。</strong>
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
            <button v-if="returning && !unavailable" class="btn" type="button"
              :disabled="!!pending" @click="command('cancel')">取消回零</button>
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

          <ArmReturnControls v-if="canReturn && confirmSession !== null" :disabled="!!pending"
            @cancel="confirmSession = null" @confirm="command('return')" />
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
        </div>
      </section>

      <section v-else-if="section === 'commands'" class="panel commands-page">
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
              <span class="quick-info">
                <span class="quick-title">{{ item.title }}</span>
                <code class="quick-code">{{ item.command }}</code>
              </span>
            </button>
          </div>
        </div>
      </section>
  </div>
</template>

<style scoped>
.follow-metrics { overflow-x: auto; }
.follow-metrics summary { cursor: pointer; }
.follow-metrics table { width: 100%; text-align: right; font-variant-numeric: tabular-nums; }
.follow-metrics th { text-align: right; }
.setup-index { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin-bottom: 20px; }
.dual-focus .setup-index { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.setup-link { resize: none; display: flex; align-items: center; gap: 9px; padding: 14px; min-width: 0; color: var(--ink); text-decoration: none; }
.setup-label { display: grid; gap: 4px; min-width: 0; }
.setup-link .icon { color: var(--clay); flex: none; }
.setup-link small { font-size: 12px; color: var(--muted); overflow-wrap: anywhere; }
.setup-link .next { margin-left: auto; transition: transform 160ms ease; }
.setup-link[aria-expanded="true"] { background: var(--clay-soft); color: var(--clay); }
.setup-link[aria-expanded="true"] .next { transform: rotate(180deg); }
.setup-link:hover, .setup-link[aria-expanded="true"] { border-color: var(--accent); }
@container main (max-width: 830px) {
  .setup-index { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .setup-link { padding: 10px; gap: 5px; flex-wrap: wrap; }
}
@container main (max-width: 380px) {
  .setup-link > .icon:first-child { display: none; }
}
@media (prefers-reduced-motion: no-preference) {
  #setup-content > * { animation: reveal 160ms ease-out; }
  @keyframes reveal { from { transform: translateY(-6px); opacity: 0; } }
}
.panel { resize: none; }
.diagnostics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.diagnostics h2 { margin: 0 0 14px; }
.diagnostics > .panel-body { min-width: 0; overflow-wrap: anywhere; }
.diagnostics > .runtime-body { align-content: start; border-left: 1px solid var(--line); }
.diagnostics > .runtime-body h2 { margin: 0; }
.docs-page { display: grid; grid-template-columns: 230px minmax(0, 1fr); align-items: start; gap: 14px; }
.docs-page:has(.is-collapsed) { grid-template-columns: max-content minmax(0, 1fr); }
@container main (max-width: 800px) {
  .diagnostics, .docs-page, .docs-page:has(.is-collapsed) { grid-template-columns: minmax(0, 1fr); }
  .diagnostics > .runtime-body { border-left: 0; border-top: 1px solid var(--line); }
}
.check-log { max-height: 180px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font: 12px/1.6 var(--font-mono); }
.runtime-group, .runtime-body { min-width: 0; }
.runtime-group .btn { justify-self: start; }
.doc-toolbar, .doc-toolbar-actions { flex-wrap: wrap; }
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
  border-color: var(--danger-line);
  background: var(--danger-soft);
  color: var(--danger);
}

/* 文档 */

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
  border: 1px solid var(--danger-line);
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

.teleop-body, .teleop-options, .teleop-controls {
  display: grid;
  min-width: 0;
  align-content: start;
  gap: 12px;
}

@container main (min-width: 900px) {
  .dual-focus .teleop-body:has(.teleop-options) {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 24px;
  }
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
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr));
  gap: 22px;
  align-items: start;
}

.quick-group {
  display: grid;
  gap: 8px;
  min-width: 0;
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

.quick-info {
  display: grid;
  gap: 3px;
  min-width: 0;
}

.quick-title {
  font-size: 12.5px;
  font-weight: 580;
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
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.quick-item:hover .quick-code {
  background: var(--paper);
}

@media (max-width: 1080px) {
  .doc-list {
    max-height: 220px;
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }
}
</style>
