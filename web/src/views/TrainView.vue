<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { datasetSummary } from '../lib/datasetSummary'
import DatasetFields, { datasetFields } from '../components/DatasetFields.vue'
import ConfigForm from '../components/ConfigForm.vue'
import PageSection from '../components/PageSection.vue'
import { subCollapsed } from '../lib/subnav'
import SubNav from '../components/SubNav.vue'
import PageHeader from '../components/PageHeader.vue'
import PolicySelect from '../components/PolicySelect.vue'
import TrainPath from '../components/TrainPath.vue'
import TrainRecommendation from '../components/TrainRecommendation.vue'
import { applyModel, scanModels, scanCheckpoints } from '../api/models'
import ColumnGrip from '../components/ColumnGrip.vue'
import { tuningWidth } from '../lib/layout'
import type { ModelApplyRequest, ModelScanResult, ModelCandidate, TrainingRecommendation } from '../api/types/model'
import { useExperiment } from '../composables/useExperiment'
import { useToast } from '../composables/useToast'
import { errorMessage } from '../lib/format'
import { getByPath, useConfigForm, type FieldSpec } from '../lib/config'

const section = ref('数据集与底模')
const visible = (...titles: string[]) => subCollapsed.value || titles.includes(section.value)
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
  { key: 'train.model_sharding', label: '模型分片', type: 'boolean' },
  { key: 'train.gpu_count', label: 'GPU 数量', type: 'number' },
  { key: 'train.distill_teacher', label: '教师权重' },
  { key: 'train.distill_weight', label: '蒸馏权重', type: 'number' },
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
const resumePath = computed(() => String(values['train.resume'] || '').trim())
const resuming = computed(() => studio.policy !== 'bc' && !!resumePath.value)
const teacher = computed(() => studio.policy === 'bc' ? String(values['train.distill_teacher'] || '').trim() : '')
const cuda = computed(() => values['train.device'] === 'cuda')
const extra = ref('{}')
const advanced = computed<{ changes: Record<string, unknown>; error: string }>(() => {
  try {
    return { changes: parseExtra(), error: '' }
  } catch (cause) {
    return { changes: {}, error: errorMessage(cause) }
  }
})
const canShard = computed(() => ready.value && studio.policy === 'smolvla' && cuda.value)
const sharding = computed(() => canShard.value && values['train.model_sharding'] === true)
// 分片固定用两张卡，单独保留普通模式下的卡数草稿。
const gpuCount = computed({
  get: () => sharding.value ? 2 : cuda.value ? values['train.gpu_count'] : 1,
  set: count => { values['train.gpu_count'] = count },
})
watch(cuda, enabled => {
  if (!enabled) values['train.model_sharding'] = false
})
const optionsError = computed(() => {
  if (!ready.value) return ''
  if (advanced.value.error) return advanced.value.error
  const count = gpuCount.value
  if (!Number.isSafeInteger(count) || count < 1) return 'GPU 数量必须是正整数。'
  const batch = values['train.batch_size']
  if (sharding.value) {
    if (!Number.isSafeInteger(batch) || batch < 1) return '模型分片的 Batch size 必须是正整数。'
    if (resumePath.value) return '模型分片仅支持新训练，请在「续训」清空恢复权重或关闭模型分片。'
    if (Object.keys(studio.config.train?.extra ?? {}).length) return '模型分片不支持 train.extra，请清空配置或关闭模型分片。'
    if (Object.keys(advanced.value.changes).length) return '模型分片不支持高级覆盖，请清空点分键 JSON 或关闭模型分片。'
  } else if (count > 1 && (!Number.isSafeInteger(batch) || batch < 1 || batch % count !== 0)) {
    return '全局 Batch size 必须是正整数且能被 GPU 数量整除。'
  }
  if (teacher.value && !teacher.value.endsWith('.pt')) return '教师权重需为本地 BC .pt 文件。'
  const weight = values['train.distill_weight']
  if (teacher.value && !(weight > 0 && weight <= 1)) return '蒸馏权重必须大于 0 且不超过 1。'
  return ''
})
const trainingStatus = computed(() => {
  if (!ready.value) return '请选择训练策略'
  return [datasetSummary(values['dataset.repo_id']) || '待填写数据集', cuda.value ? `GPU × ${gpuCount.value || '—'}` : 'CPU', tuningSummary.value,
    sharding.value && '模型分片', resumePath.value ? '续训' : '新训练', teacher.value && '蒸馏'].filter(Boolean).join(' · ')
})
const allowSharding = computed(() => !advanced.value.error && !Object.keys(advanced.value.changes).length &&
  !Object.keys(studio.config.train?.extra ?? {}).length)
const recommendationInputs = computed(() => ({
  sharding: sharding.value || undefined,
  allow_sharding: studio.policy === 'smolvla' && !allowSharding.value ? false : undefined,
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
watch(() => route.query, importRoot)
watch(() => studio.config, () => {
  if (studio.config.train?.model_sharding == null) values['train.model_sharding'] = false
  if (studio.config.train?.gpu_count == null) values['train.gpu_count'] = 1
  if (studio.config.train?.distill_weight == null) values['train.distill_weight'] = 0.5
  if (!Object.keys(retained).length) importRoot()
  else Object.assign(values, retained)
}, { immediate: true })

function applyRecommendation(changes: TrainingRecommendation['values']) {
  if (locked.value || resumePath.value || advanced.value.error) return
  Object.assign(values, changes)
  toast.push('ok', '建议已填入训练参数，可继续调整。')
}
const advice = ref<InstanceType<typeof TrainRecommendation>>()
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
    if (version !== checkpointVersion || studio.policy !== policy) return
    checkpoints.value = result.candidates ?? []
    const missing = result.unavailable_last?.[0]
    if (missing && !checkpoints.value.some(item => item.status === 'ok')) {
      checkpointError.value = `${missing} 无法续训，请核对策略、链接目标和训练状态文件。`
    }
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
  const changes = parsed as Record<string, unknown>
  for (const [key, value] of Object.entries(changes)) {
    const path = key.trim().replace(/^[+~]+/, '')
    if (path === 'train.model_sharding' || (path === 'train' && value && typeof value === 'object' && 'model_sharding' in value)) {
      throw new Error('请通过「训练调参」中的模型分片开关设置并行方式。')
    }
  }
  return changes
}

function overrides() {
  if (optionsError.value) throw new Error(optionsError.value)
  const changes = { ...advanced.value.changes, ...collect() }
  for (const { key } of fields) {
    if (values[key] !== '' && values[key] != null) changes[key] = values[key]
  }
  if (studio.policy === 'smolvla') changes['train.model_sharding'] = sharding.value
  else delete changes['train.model_sharding']
  changes['train.gpu_count'] = gpuCount.value
  if (values['train.resume']) changes['train.resume'] = resumePath.value || null
  if (studio.policy === 'bc') {
    changes['train.distill_teacher'] = teacher.value || null
    if (!teacher.value) delete changes['train.distill_weight']
  } else {
    delete changes['train.distill_teacher']
    delete changes['train.distill_weight']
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
  if (!ready.value || optionsError.value) return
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
</script>

<template>
  <SubNav v-model:section="section" :items="[
    { group: '参数', title: '数据集与底模', target: '[data-layout-id=parameters]', summary: datasetSummary(values['dataset.repo_id']) || '数据来源与底模路径' },
    { group: '参数', title: '训练调参', target: '[data-layout-id=tuning]', summary: draftCommand !== undefined ? '命令已手动编辑' : tuningSummary || '参数建议与命令行' },
    { group: '功能', title: '续训', target: '[data-layout-id=resume]', summary: resumePath ? '已选择恢复权重' : '从检查点继续训练' },
    { group: '功能', title: '蒸馏', target: '[data-layout-id=distill]', summary: teacher ? '已设置教师权重' : 'BC 教师与学生' },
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

  <div class="form-actions train-actions">
    <span class="form-message" role="status">{{ trainingStatus }}</span>
    <button class="btn" type="button" :disabled="locked || !!optionsError" @click="check">校验配置</button>
    <button class="btn primary" type="button" :disabled="locked || !!optionsError" @click="start">
      {{ busy ? '正在提交…' : '开始训练' }}
    </button>
  </div>
  <p v-if="optionsError" class="error-text" role="alert">{{ optionsError }}</p>
  <p v-else-if="message" class="form-message" role="status">{{ message }}</p>

  <div class="wide-layout train-layout" :class="{ standalone: !subCollapsed }">
    <PageSection v-show="visible('数据集与底模')" v-panel-size data-layout-id="parameters" title="数据集与底模">
      <div class="panel-body">
        <div class="training-fields">
          <DatasetFields hide-fractions ref="datasetPanel" :values="values" :disabled="locked" :ready="ready" />
          <TrainPath :key="studio.policy + '-base'" id="policy.pretrained" v-model="values['policy.pretrained']" label="底模路径"
            placeholder="models/ 下的本地目录" :policy="studio.policy" :expected="modelScan?.expected" :models-dir="modelScan?.models_dir" :candidates="modelScan?.candidates ?? []"
            :scanning="modelScanning" :disabled="locked" :error="modelScanError" @scan="scanModel" @saved="adviceVersion++; scanModel()" />
        </div>
        <div class="form-actions">
          <button class="btn" type="button" :disabled="locked || modelScanning || !modelPath" @click="applyDetected">
            {{ applying ? '保存中…' : '保存底模路径' }}
          </button>
        </div>
      </div>
    </PageSection>

    <div v-show="subCollapsed || section !== '数据集与底模'" ref="workspace" class="train-workspace" :class="{ 'single-pane': !visible('训练调参') }"
      :style="{ '--tuning-width': tuningWidth ? tuningWidth + 'px' : undefined }">
      <div class="training-options">
        <PageSection v-show="visible('训练调参')" v-panel-size data-layout-id="tuning" title="训练调参">
          <div class="panel-body">
            <div class="training-fields">
              <ConfigForm :fields="tuningFields" :values="values" :disabled="locked" />
              <label v-if="canShard" class="check-row">
                <input v-model="values['train.model_sharding']" type="checkbox" :disabled="locked" />
                模型分片
              </label>
              <label v-if="cuda" class="field">
                <span class="field-label">GPU 数量</span>
                <input v-model.number="gpuCount" type="number" min="1" step="1"
                  aria-label="GPU 数量" :disabled="locked || sharding" />
                <span v-if="sharding" class="field-hint">同一个 SmolVLA 模型按层分布在两张 GPU 上，每个样本依次经过两张卡，全局批量可设为 1。</span>
                <span v-else class="field-hint">多卡数据并行时自动选择可用显存较大的 GPU，均分全局批量。</span>
                <span v-if="!sharding && gpuCount > 1 && !optionsError" class="field-hint">每张卡 {{ values['train.batch_size'] / gpuCount }} 个样本</span>
              </label>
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
        </PageSection>
        <PageSection v-show="visible('续训')" v-panel-size data-layout-id="resume" title="续训">
          <div class="panel-body option-fields">
            <TrainPath :key="studio.policy + '-resume'" id="train.resume" v-model="values['train.resume']" label="恢复权重"
              placeholder="可选，填写或选择检查点" :candidates="checkpoints"
              :scanning="checkpointBusy" :disabled="locked" :error="checkpointError" @scan="loadCheckpoints" />
            <p v-if="sharding" class="note">模型分片仅支持新训练。如需续训，请在「训练调参」关闭模型分片。</p>
            <p v-else class="note">训练总步数须大于已完成步数。原生策略单卡恢复单卡检查点时沿用原批量，涉及多卡时按当前全局批量分配。</p>
            <button class="btn" type="button" :disabled="locked || !resumePath" @click="values['train.resume'] = ''">清空恢复权重</button>
          </div>
        </PageSection>
        <PageSection v-show="visible('蒸馏')" v-panel-size data-layout-id="distill" title="蒸馏">
          <div class="panel-body option-fields">
            <p v-if="!ready || studio.policy !== 'bc'" class="note">仅 BC 支持动作蒸馏。请选择 BC 策略后设置教师权重。</p>
            <template v-else>
              <p class="note">使用同构 BC 教师的动作指导学生训练，可同时续训。教师权重留空时不启用蒸馏。</p>
              <label class="field">
                <span class="field-label">教师权重</span>
                <input v-model="values['train.distill_teacher']" list="teacher-checkpoints" spellcheck="false"
                  placeholder="本地 BC 检查点 bc.pt" :disabled="locked" />
              </label>
              <datalist id="teacher-checkpoints">
                <option v-for="item in checkpoints.filter(c => c.status === 'ok')" :key="item.path" :value="item.path" />
              </datalist>
              <label class="field">
                <span class="field-label">蒸馏权重</span>
                <input v-model.number="values['train.distill_weight']" type="number" min="0" max="1" step="any"
                  :disabled="locked || !teacher" />
              </label>
              <p class="note">取值大于 0 且不超过 1。设为 1 时仅学习教师动作。</p>
              <button class="btn" type="button" :disabled="locked || !teacher" @click="values['train.distill_teacher'] = ''">关闭蒸馏</button>
            </template>
          </div>
        </PageSection>
      </div>
      <ColumnGrip v-if="visible('训练调参')" label="调整调参与建议栏宽度" :width="currentWidth"
        :resize="resizeTuning" @reset="resizeTuning()" />
      <div v-show="visible('训练调参')" class="wide-aside">
        <PageSection v-panel-size data-layout-id="config" title="训练参数建议">
          <template #actions>
            <button v-if="advice?.hasSuggestions" class="btn" type="button" :disabled="locked || !!resumePath || !!advanced.error"
              @click="advice.apply()">应用建议</button>
            <button class="btn ghost" type="button" :disabled="locked || !!resumePath || !!advanced.error" @click="adviceVersion++">重新估算</button>
          </template>
          <div class="panel-body">
            <TrainRecommendation v-if="ready" ref="advice" :key="adviceVersion" :inputs="recommendationInputs" :fields="tuningFields"
              :disabled="locked || !!advanced.error" :resuming="!!resumePath" @apply="applyRecommendation" />
          </div>
        </PageSection>

        <section v-panel-size data-layout-id="command" class="panel command-panel" aria-label="训练命令预览">
          <div class="command-tools">
            <button v-if="draftCommand !== undefined" class="btn ghost" type="button"
              :disabled="!generatedCommand" @click="draftCommand = undefined">恢复表单命令</button>
            <button class="btn" type="button" :disabled="!commandText.trim()" @click="copyCommand">复制</button>
          </div>
          <p v-if="commandError" class="error-text" role="alert">{{ commandError }}</p>
          <p v-if="draftCommand !== undefined" class="note">复制使用编辑稿，开始训练仍使用表单参数。</p>
          <textarea v-model="commandText" class="command-text input" aria-label="训练命令" spellcheck="false"
            :placeholder="commandBusy ? '生成中…' : '输入训练命令'" rows="10" />
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.training-fields { display: grid; grid-template-columns: minmax(0, 1fr); gap: 18px; container-type: inline-size; }
.training-fields :deep(.field-label) { flex-wrap: wrap; }
.training-fields :deep(.field input), .training-fields :deep(.field select) { min-width: 0; }
.train-actions { margin: 0 0 16px; border: none; padding: 0; }
.training-options, .option-fields { display: grid; min-width: 0; gap: 16px; }
.option-fields { grid-template-columns: minmax(0, 1fr); }
.option-fields .btn { justify-self: start; }
.option-fields p { margin: 0; }
.train-layout.standalone, .train-workspace.single-pane { display: block; }
.train-layout.standalone > :deep(.column-grip) { display: none; }
.train-workspace { position: relative; display: grid; grid-template-columns: clamp(240px, var(--tuning-width, min(44%, 100% - 360px)), 100% - 296px) minmax(0, 1fr); align-items: start; gap: 16px; min-width: 0; }
.train-layout > .panel, .training-options > .panel { min-width: 0; }
.train-workspace .panel-head { flex-wrap: wrap; }
.train-layout.standalone :deep([data-layout-id="tuning"] .panel-title) { display: flex; align-items: center; min-height: var(--control-height); }
.train-workspace > .column-grip { left: -14px; }
@container main (min-width: 960px) {
  .wide-layout.train-layout:not(.dual-focus *) {
    grid-template-columns: clamp(280px, var(--split-width, 33%), 100% - 630px) minmax(0, 1fr);
  }
}
@container main (max-width: 959px) {
  .train-layout:not(.standalone) .train-workspace { grid-template-columns: minmax(0, 1fr); }
  .train-workspace > .column-grip { display: none; }
}
@container main (max-width: 740px) {
  .standalone .train-workspace { grid-template-columns: minmax(0, 1fr); }
}
/* 仅改变网格位置，保留调参草稿及原先的三栏宽度。 */
@container main (min-width: 741px) {
  .train-layout.standalone .train-workspace > .column-grip { display: block; }
  .dual-focus .wide-layout.train-layout {
    grid-template-columns: clamp(280px, var(--split-width, 42%), 100% - 320px) minmax(0, 1fr);
    grid-template-rows: max-content 1fr;
    row-gap: 16px;
  }
  .dual-focus .train-layout > :deep(.column-grip) { grid-row: 1 / 3; }
  .dual-focus .train-workspace { display: contents; }
  .dual-focus .train-workspace > .column-grip { display: none; }
  .dual-focus .train-workspace > .training-options { grid-column: 1; grid-row: 2; }
  .dual-focus .train-workspace > .wide-aside { grid-column: 2; grid-row: 1 / 3; }
}
.form-actions { flex-wrap: wrap; }
@container (max-width: 335px) {
  .training-fields :deep(.form-grid) { grid-template-columns: minmax(0, 1fr); }
}

.extra-field { margin-top: 16px; border-top: 1px solid var(--line); }
.extra-field summary { cursor: pointer; padding: 12px 0; color: var(--ink-soft); font-size: 13px; font-weight: 540; }

.command-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  width: 100%;
  max-width: min(100%, 28rem);
  justify-self: start;
}
.command-tools {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
  padding: 8px 10px 0;
  background: var(--bone);
  border-radius: var(--radius-sm) var(--radius-sm) 0 0;
}
.command-panel p { background: var(--bone); margin: 0; padding: 6px 14px 0; overflow-wrap: anywhere; }
.command-panel .btn { min-height: 30px; padding: 5px 10px; font-size: 12px; }
.command-text {
  flex: 1 1 auto;
  min-height: 6rem;
  field-sizing: content;
  resize: none;
  border: 0;
  border-radius: 0 0 var(--radius-sm) var(--radius-sm);
  padding: 6px 14px 14px;
  background: var(--bone);
  overflow-wrap: anywhere;
  font: 12px/1.65 var(--font-mono);
  white-space: pre-wrap;
}
.command-text:focus { outline: 1px solid var(--clay); outline-offset: -1px; }
</style>
