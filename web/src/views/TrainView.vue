<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { datasetSummary } from '../lib/datasetSummary'
import DatasetFields, { datasetFields } from '../components/DatasetFields.vue'
import ConfigForm from '../components/ConfigForm.vue'
import FoldPanel from '../components/FoldPanel.vue'
import SubNav from '../components/SubNav.vue'
import PageHeader from '../components/PageHeader.vue'
import PolicySelect from '../components/PolicySelect.vue'
import TrainPath from '../components/TrainPath.vue'
import TrainRecommendation from '../components/TrainRecommendation.vue'
import { applyModel, scanModels, scanCheckpoints } from '../api/models'
import ColumnGrip from '../components/ColumnGrip.vue'
import { tuningFolded, tuningWidth } from '../lib/layout'
import GpuCleanup from '../components/GpuCleanup.vue'
import type { ModelApplyRequest, ModelScanResult, ModelCandidate, TrainingRecommendation } from '../api/types/model'
import { useExperiment } from '../composables/useExperiment'
import { useToast } from '../composables/useToast'
import { errorMessage } from '../lib/format'
import { getByPath, useConfigForm, type FieldSpec } from '../lib/config'

const parametersOpen = ref(true)
const adviceOpen = ref(true)
const datasetPanel = ref<InstanceType<typeof DatasetFields>>()
const tuningFields: FieldSpec[] = [
  { key: 'train.steps', label: '训练步数', type: 'number' },
  { key: 'train.batch_size', label: 'Batch size', type: 'number' },
  { key: 'train.lr', label: '学习率', type: 'number' },
  { key: 'train.device', label: '设备', type: 'select', options: ['cuda', 'cpu'] },
  { key: 'train.checkpoint_every', label: '保存间隔', type: 'number' },
]
const fields: FieldSpec[] = [
  ...datasetFields, ...tuningFields,
  { key: 'policy.pretrained', blank: true, label: '底模路径' },
  { key: 'train.resume', blank: true, label: '恢复权重' },
]

const { studio, busy, message, validate, launch } = useExperiment('train')
const toast = useToast()
const route = useRoute()
const applying = ref(false)
const { values, collect } = useConfigForm(fields, computed(() => studio.config))
const ready = computed(() => Boolean(studio.selectedPolicy && studio.config.train) &&
  (!studio.config.policy?.name || studio.config.policy.name === studio.policy))
const locked = computed(() => studio.loading || busy.value || applying.value || !ready.value)
const tuningSummary = computed(() => {
  if (!ready.value) return ''
  const steps = values['train.steps']
  const batch = values['train.batch_size']
  return [Number.isFinite(batch) && `Batch ${batch}`, Number.isFinite(steps) && `${steps} 步`].filter(Boolean).join(' · ')
})
const resuming = computed(() => studio.policy !== 'bc' && !!String(values['train.resume']).trim())
const recommendationInputs = computed(() => ({
  policy: studio.policy,
  pretrained: String(values['policy.pretrained'] || '').trim() || null,
  root: String(values['dataset.root'] || '').trim() || null,
  train_fraction: !values['dataset.split_file'] && values['dataset.train_fraction'] || undefined,
}))

// 在 useConfigForm 根据新策略重置前，保留当前数据集。仅重载同一策略时保留调参草稿。
let retained: Record<string, unknown> = {}
watch(() => studio.config, (next, prev) => {
  retained = {}
  if (!prev.dataset) return
  for (const { key } of fields) {
    if (key.startsWith('dataset.') || next.policy?.name === prev.policy?.name) retained[key] = values[key]
  }
}, { flush: 'sync' })
function importRoot() {
  const root = route.query.root
  if (typeof root !== 'string' || !root.trim()) return
  values['dataset.root'] = root.trim()
  values['dataset.split_file'] = String(route.query.split_file || '')
  if (typeof route.query.repo_id === 'string') values['dataset.repo_id'] = route.query.repo_id
  for (const key of ['train_fraction', 'val_fraction']) {
    if (typeof route.query[key] === 'string') values['dataset.' + key] = Number(route.query[key])
  }
}
watch(() => route.query, importRoot, { immediate: true })
watch(() => studio.config, () => {
  if (!Object.keys(retained).length) importRoot()
  else Object.assign(values, retained)
})

function applyRecommendation(changes: TrainingRecommendation['values']) {
  if (locked.value || resuming.value) return
  Object.assign(values, changes)
  toast.push('ok', '建议已填入训练参数，可继续调整。')
}
const extra = ref('{}')
const adviceVersion = ref(0)
const generatedCommand = ref('')
const draftCommand = ref<string>()
const commandText = computed({
  get: () => draftCommand.value ?? generatedCommand.value,
  set: (value: string) => { draftCommand.value = value === generatedCommand.value ? undefined : value },
})

const workspace = ref<HTMLElement>()
function currentWidth() {
  return workspace.value ? parseFloat(getComputedStyle(workspace.value).gridTemplateColumns) : 0
}
function resizeTuning(width?: number) {
  const el = workspace.value
  if (!el) return
  tuningWidth.value = width === undefined ? undefined : Math.round(Math.max(240, Math.min(width, el.clientWidth - 296, 2000)))
  el.querySelectorAll<HTMLElement>('.panel').forEach(panel => panel.style.removeProperty('width'))
}

const commandBusy = ref(false)
const commandError = ref('')
const terminalBusy = ref(false)

const modelScan = ref<ModelScanResult | null>(null)
const modelScanning = ref(false)
const modelScanError = ref('')

const modelPath = computed(() => String(values['policy.pretrained'] || '').trim())
const checkpoints = ref<ModelCandidate[]>([])
const checkpointBusy = ref(false)
const checkpointError = ref('')
let checkpointVersion = 0
async function loadCheckpoints() {
  const version = ++checkpointVersion
  const policy = studio.policy
  checkpointBusy.value = true
  checkpointError.value = ''
  checkpoints.value = []
  try {
    const result = await scanCheckpoints(policy)
    if (version === checkpointVersion && studio.policy === policy) checkpoints.value = result.candidates ?? []
  } catch (cause) {
    if (version === checkpointVersion) checkpointError.value = '扫描权重失败。' + errorMessage(cause)
  } finally {
    if (version === checkpointVersion) checkpointBusy.value = false
  }
}

let scanVersion = 0
async function scanModel() {
  const version = ++scanVersion
  const policy = studio.policy
  modelScanning.value = true
  modelScanError.value = ''
  try {
    const result = await scanModels(policy)
    if (studio.policy !== policy || version !== scanVersion) return
    modelScan.value = result
  } catch (cause) {
    if (studio.policy !== policy || version !== scanVersion) return
    modelScan.value = null
    modelScanError.value = `扫描底模失败：${errorMessage(cause)}`
  } finally {
    if (version === scanVersion) modelScanning.value = false
  }
}

/** 把表单里的底模路径写入 policy 组；模型缺失属于业务结果，就地展示 detail。 */
async function applyDetected() {
  const path = String(values['policy.pretrained'] ?? '').trim()
  const payload: ModelApplyRequest = { policy: studio.policy, save: true }
  if (path) payload.path = path

  applying.value = true
  message.value = ''
  try {
    const result = await applyModel(payload)
    if (payload.policy !== studio.policy) return
    if (!result.ok) {
      await scanModel()
      message.value = result.detail || '底模检测未通过，请确认 models/ 下的目录完整。'
      return
    }
    message.value = result.saved
      ? `底模配置已写入：${result.path}`
      : `底模检测通过，未写入配置：${result.path}`
    toast.push('ok', result.saved ? '底模配置已保存' : '底模检测通过')
    if (result.saved) {
      values['policy.pretrained'] = result.path
      await studio.loadConfig()
    }
    await scanModel()
  } catch (cause) {
    message.value = `保存底模失败：${errorMessage(cause)}`
  } finally {
    applying.value = false
  }
}

function parseExtra(): Record<string, unknown> {
  const text = extra.value.trim()
  if (!text) return {}
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    throw new Error('高级覆盖不是合法 JSON')
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('高级覆盖必须是 JSON 对象')
  }
  return parsed as Record<string, unknown>
}

function overrides() {
  const changes = { ...parseExtra(), ...collect() }
  for (const { key } of fields) {
    if (values[key] !== '' && values[key] != null) changes[key] = values[key]
  }
  return changes
}

let commandVersion = 0
async function refreshCommand(changes: Record<string, unknown>) {
  const version = ++commandVersion
  commandError.value = ''
  commandBusy.value = true
  try {
    const result = await studio.command({ action: 'train', policy: studio.policy, overrides: changes })
    if (version !== commandVersion) return
    const annotations = ['policy.plugin', 'backend.train_command'].flatMap(key => {
      const value = getByPath(studio.config, key)
      return value ? ['# ' + key + ' = ' + String(value).replace(/[\r\n]/g, ' ')] : []
    })
    generatedCommand.value = [...annotations, result.multiline || result.display].join('\n')
  } catch (cause) {
    if (version === commandVersion) commandError.value = errorMessage(cause)
  } finally {
    if (version === commandVersion) commandBusy.value = false
  }
}

watch(() => studio.selectedPolicy, selection => {
  modelScan.value = null
  message.value = ''
  if (!selection) {
    checkpoints.value = []
    return
  }
  void scanModel()
  void loadCheckpoints()
}, { immediate: true })

// 表单变化只刷新生成结果，手动编辑的副本由用户决定何时还原。
watch([values, extra, ready, () => studio.policy], (_, __, onCleanup) => {
  ++commandVersion
  generatedCommand.value = ''
  commandError.value = ''
  commandBusy.value = false
  if (!ready.value) return
  const timer = window.setTimeout(() => {
    try {
      void refreshCommand(overrides())
    } catch (cause) {
      commandError.value = errorMessage(cause)
    }
  }, 350)
  onCleanup(() => window.clearTimeout(timer))
}, { immediate: true, deep: true })

function checkInputs() {
  if (!String(values['dataset.repo_id'] || '').trim()) throw new Error('请填写或选择数据集 repo_id。')
  if ((modelScan.value?.needs_pretrained ?? !['bc', 'act'].includes(studio.policy)) && !modelPath.value && !resuming.value) throw new Error('请选择底模路径。')
}

async function start() {
  try {
    checkInputs()
    datasetPanel.value?.remember()
    await launch(overrides())
  } catch (cause) {
    message.value = errorMessage(cause)
  }
}

async function check() {
  try {
    const changes = overrides()
    const policy = studio.policy
    const config = await validate(changes)
    if (config && policy === studio.policy && ready.value) {
      await refreshCommand(changes)
    }
  } catch (cause) {
    message.value = errorMessage(cause)
  }
}

async function copyCommand() {
  if (!commandText.value) return
  try {
    await navigator.clipboard.writeText(commandText.value)
    message.value = '命令已复制。'
    toast.push('ok', '命令已复制')
  } catch {
    message.value = '复制失败，请手动选择命令。'
  }
}

async function openTerminal() {
  terminalBusy.value = true
  try {
    checkInputs()
    const result = await studio.terminal({
      action: 'train',
      policy: studio.policy,
      overrides: overrides(),
    })
    message.value = `已在 ${result.terminal} 中打开训练命令。`
  } catch (cause) {
    message.value = errorMessage(cause)
  } finally {
    terminalBusy.value = false
  }
}

function closeBrowser() {
  window.close()
  window.setTimeout(() => {
    if (!window.closed) {
      message.value = '浏览器不允许脚本关闭此页面，请手动关闭标签页。'
      toast.push('error', message.value)
    }
  }, 200)
}
</script>

<template>
  <SubNav :items="[
    { group: '参数', title: '数据集与底模', icon: 'inspect', target: '[data-layout-id=parameters]', summary: datasetSummary(values['dataset.repo_id']) || '数据来源与底模路径' },
    { group: '参数', title: '训练调参', icon: 'config', target: '[data-layout-id=tuning]', summary: tuningSummary || '步数、批量与学习率' },
    { group: '功能', title: '训练参数建议', icon: 'evaluate', target: '[data-layout-id=config]', summary: '估算并应用建议' },
    { group: '功能', title: '命令行', icon: 'terminal', target: '[data-layout-id=command]', summary: draftCommand === undefined ? '预览与复制命令' : '已手动编辑' },
  ]" />
  <PageHeader
    title="模型训练"
    description="先选择策略。划分比例沿用数据集检查中的设置，指定固定划分文件时优先使用该文件。"
  >
    <template #actions>
      <PolicySelect />
      <RouterLink to="/jobs" class="btn ghost">运行记录</RouterLink>
    </template>
  </PageHeader>

  <div class="wide-layout train-layout">
    <FoldPanel v-panel-size data-layout-id="parameters" title="数据集与底模" v-model:open="parametersOpen"
      :summary="datasetSummary(values['dataset.repo_id'])">
      <div class="panel-body">
        <div class="training-fields">
          <DatasetFields hide-fractions ref="datasetPanel" :values="values" :disabled="locked" :ready="ready" />
          <TrainPath :key="studio.policy + '-base'" id="policy.pretrained" v-model="values['policy.pretrained']" label="底模路径"
            placeholder="models/ 下的本地目录" :policy="studio.policy" :expected="modelScan?.expected" :models-dir="modelScan?.models_dir" :candidates="modelScan?.candidates ?? []"
            :scanning="modelScanning" :disabled="locked" :error="modelScanError" @scan="scanModel" @saved="adviceVersion++; scanModel()" />
        </div>
        <div class="form-actions">
          <span class="form-message">{{ message }}</span>
          <button class="btn" type="button" :disabled="locked" @click="check">校验配置</button>
          <button class="btn" type="button" :disabled="locked || modelScanning || !modelPath" @click="applyDetected">
            {{ applying ? '保存中…' : '保存底模路径' }}
          </button>
          <button class="btn primary" type="button" :disabled="locked" @click="start">
            {{ busy ? '正在提交…' : '开始训练' }}
          </button>
        </div>
      </div>
    </FoldPanel>

    <div ref="workspace" class="train-workspace" :class="{ folded: tuningFolded }"
      :style="{ '--tuning-width': tuningWidth ? tuningWidth + 'px' : undefined }">
      <FoldPanel v-panel-size data-layout-id="tuning" title="训练调参" :summary="tuningSummary"
        :open="!tuningFolded" @update:open="tuningFolded = !$event">
        <div class="panel-body">
          <div class="training-fields">
            <ConfigForm :fields="tuningFields" :values="values" :disabled="locked" />
            <TrainPath :key="studio.policy + '-resume'" id="train.resume" v-model="values['train.resume']" label="恢复权重"
              placeholder="可选，填写或选择检查点" :candidates="checkpoints"
              :scanning="checkpointBusy" :disabled="locked" :error="checkpointError" @scan="loadCheckpoints" />
          </div>

          <details class="extra-field">
            <summary>高级覆盖 <span v-if="extra.trim() && extra.trim() !== '{}'" class="tag" data-kind="shared">已填写</span></summary>
            <label class="field">
              <span class="field-label">点分键 JSON</span>
              <textarea v-model="extra" spellcheck="false" :disabled="locked" />
              <span class="field-hint">
                例如 <span class="inline-code">{"+train.extra.num_workers": 2}</span>。同名参数以表单为准。
              </span>
            </label>
          </details>
        </div>
      </FoldPanel>
      <ColumnGrip v-if="!tuningFolded" label="调整调参与建议栏宽度" :width="currentWidth"
        :resize="resizeTuning" @reset="resizeTuning()" />
      <div class="wide-aside">
        <FoldPanel v-panel-size data-layout-id="config" title="训练参数建议" v-model:open="adviceOpen">
          <template #actions>
            <button class="btn ghost" type="button" :disabled="locked || resuming" @click="adviceVersion++">重新估算</button>
          </template>
          <div class="panel-body">
            <TrainRecommendation v-if="ready" :key="adviceVersion" :inputs="recommendationInputs" :fields="tuningFields"
              :disabled="locked" :resuming="resuming" @apply="applyRecommendation" />
          </div>
        </FoldPanel>

        <section v-panel-size data-layout-id="command" class="panel command-panel">
          <header class="panel-head">
            <span class="panel-title">命令行</span>
            <div class="command-tools">
              <button v-if="draftCommand !== undefined" class="btn ghost" type="button"
                :disabled="!generatedCommand" @click="draftCommand = undefined">恢复表单命令</button>
              <button class="btn" type="button" :disabled="!commandText.trim()" @click="copyCommand">复制</button>
            </div>
            <div class="command-actions">
              <button class="btn" type="button" :disabled="locked || terminalBusy || commandBusy" @click="openTerminal">
                {{ terminalBusy ? '正在打开…' : '打开终端' }}
              </button>
              <button class="btn" type="button" @click="closeBrowser">关闭浏览器</button>
              <GpuCleanup @refresh="adviceVersion++" />
            </div>
            <p v-if="commandError" class="error-text">{{ commandError }}</p>
            <p v-if="draftCommand !== undefined" class="note">已编辑，复制会使用下方文本。打开终端和开始训练仍使用表单参数。</p>
          </header>
          <textarea v-model="commandText" class="command-text input" aria-label="训练命令" spellcheck="false"
              :placeholder="commandBusy ? '生成中…' : '输入训练命令'" rows="15" />
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.training-fields { display: grid; grid-template-columns: minmax(0, 1fr); gap: 18px; container-type: inline-size; }
.training-fields :deep(.field-label) { flex-wrap: wrap; }
.training-fields :deep(.field input), .training-fields :deep(.field select) { min-width: 0; }
/* 双侧栏展开时给调参栏保留约 64px 的拖动余量。 */
.train-workspace { position: relative; display: grid; grid-template-columns: clamp(240px, var(--tuning-width, min(44%, 100% - 360px)), 100% - 296px) minmax(0, 1fr); align-items: start; gap: 16px; min-width: 0; }
.train-workspace.folded { grid-template-columns: minmax(0, 1fr); }
.train-layout > .panel, .train-workspace > .panel { min-width: 0; }
.train-workspace .panel-head { flex-wrap: wrap; }
.train-workspace > .column-grip { left: -14px; }
@container main (min-width: 960px) {
  .wide-layout.train-layout:not(.dual-focus *):not(:has(.folded, .is-collapsed[data-layout-id="parameters"])) {
    grid-template-columns: clamp(280px, var(--split-width, 33%), 100% - 630px) minmax(0, 1fr);
  }
}
@container main (max-width: 959px) {
  .train-workspace { grid-template-columns: minmax(0, 1fr); }
  .train-workspace > .column-grip { display: none; }
}
/* 仅改变网格位置，保留调参草稿及原先的三栏宽度。 */
@container main (min-width: 741px) {
  .dual-focus .wide-layout.train-layout {
    grid-template-columns: clamp(280px, var(--split-width, 42%), 100% - 320px) minmax(0, 1fr);
    grid-template-rows: max-content 1fr;
    row-gap: 16px;
  }
  .dual-focus .train-layout > :deep(.column-grip) { grid-row: 1 / 3; }
  .dual-focus .train-workspace { display: contents; }
  .dual-focus .train-workspace > .column-grip { display: none; }
  .dual-focus .train-workspace > .panel { grid-column: 1; grid-row: 2; }
  .dual-focus .train-workspace > .wide-aside { grid-column: 2; grid-row: 1 / 3; }
}
.form-actions { flex-wrap: wrap; }
@container (max-width: 335px) {
  .training-fields :deep(.form-grid) { grid-template-columns: minmax(0, 1fr); }
}

.extra-field { margin-top: 16px; border-top: 1px solid var(--line); }
.extra-field summary { cursor: pointer; padding: 12px 0; color: var(--ink-soft); font-size: 13px; font-weight: 540; }

.command-panel { display: flex; flex-direction: column; }
.command-panel .panel-head { flex: none; gap: 10px; padding: 12px 16px; }
.command-panel .panel-head p { margin: 0; flex-basis: 100%; }
.command-tools, .command-actions { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.command-tools { margin-left: auto; }
.command-actions { flex-basis: 100%; }
.command-panel .btn { min-height: 30px; padding: 5px 10px; font-size: 12px; }
.command-text {
  flex: 1 1 auto;
  min-height: 120px;
  resize: none;
  border: 0;
  border-radius: 0;
  padding: 14px 16px;
  background: var(--bone);
  overflow-wrap: anywhere;
  font: 12px/1.65 var(--font-mono);
  white-space: pre-wrap;
}
.command-text:focus { outline: 1px solid var(--clay); outline-offset: -1px; }
</style>
