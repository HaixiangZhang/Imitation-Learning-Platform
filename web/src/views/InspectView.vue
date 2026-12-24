<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import { useRouter } from 'vue-router'

import { api } from '../api/client'
import type { DatasetPreview, DatasetPreviewNode, DatasetScan, DatasetScanEntry } from '../api/types'
import type { DatasetQuality } from '../api/types/quality'
import DeleteButton from '../components/DeleteButton.vue'
import { datasetSummary } from '../lib/datasetSummary'
import DatasetFields, { datasetFields } from '../components/DatasetFields.vue'
import DatasetMergeCard from '../components/DatasetMergeCard.vue'
import DatasetEditCard from '../components/DatasetEditCard.vue'
import FoldPanel from '../components/FoldPanel.vue'
import { subCollapsed } from '../lib/subnav'
import SubNav from '../components/SubNav.vue'
import PageHeader from '../components/PageHeader.vue'
import QualityPanel from '../components/QualityPanel.vue'
import { useExperiment } from '../composables/useExperiment'
import { errorMessage } from '../lib/format'
import { useConfigForm } from '../lib/config'

const parametersOpen = ref(true)
const { studio, busy, message, launch } = useExperiment('inspect')
const { values, collect } = useConfigForm(datasetFields, computed(() => studio.config))
const datasetPanel = ref<InstanceType<typeof DatasetFields>>()

const router = useRouter()
const trainingRoot = computed(() => String(values['dataset.root'] ?? '').trim())

function openTraining() {
  if (!trainingRoot.value || locked.value) return
  datasetPanel.value?.remember()
  const query: Record<string, string> = { root: trainingRoot.value }
  for (const key of ['repo_id', 'train_fraction', 'val_fraction', 'split_file']) {
    const value = values['dataset.' + key]
    if (value !== '' && value != null) query[key] = String(value)
  }
  void router.push({ name: 'train', query })
}

const preview = ref<DatasetPreview | null>(null)
const previewBusy = ref(false)
const previewMessage = ref('')
const quality = ref<DatasetQuality | null>(null)
const qualityBusy = ref(false)
const qualityMessage = ref('')
const scan = ref<DatasetScan | null>(null)
const scanBusy = ref(false)
const scanMessage = ref('')
const deleting = ref(false)
const selectionCleared = ref(false)
let previewVersion = 0

const flatTree = computed(() => {
  const rows: { name: string; type: string; size?: number | null; depth: number }[] = []
  function walk(nodes: DatasetPreviewNode[] | undefined, depth: number) {
    for (const node of nodes ?? []) {
      rows.push({ name: node.name, type: node.type, size: node.size, depth })
      if (node.children?.length) walk(node.children, depth + 1)
    }
  }
  walk(preview.value?.tree, 0)
  return rows
})

function formatSize(size: number | null | undefined) {
  if (size == null) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

async function loadQuality(version = previewVersion) {
  const path = preview.value?.path || ''
  if (!path) {
    quality.value = null
    return
  }
  qualityBusy.value = true
  qualityMessage.value = ''
  try {
    const query = new URLSearchParams({ path, policy: studio.policy })
    const next = await api.get<DatasetQuality>(`/dataset/quality?${query.toString()}`)
    if (version === previewVersion) quality.value = next
  } catch (cause) {
    if (version === previewVersion) qualityMessage.value = errorMessage(cause)
  } finally {
    if (version === previewVersion) qualityBusy.value = false
  }
}

async function loadPreview() {
  const version = ++previewVersion
  if (!trainingRoot.value) {
    preview.value = quality.value = null
    previewBusy.value = qualityBusy.value = false
    return
  }
  selectionCleared.value = false
  preview.value = quality.value = null
  qualityMessage.value = ''
  qualityBusy.value = false
  previewBusy.value = true
  previewMessage.value = ''
  try {
    const root = String(values['dataset.root'] || '').trim() || undefined
    const result = await studio.datasetPreview({ policy: studio.policy, root })
    if (version !== previewVersion) return
    preview.value = result
    await loadQuality(version)
  } catch (cause) {
    if (version !== previewVersion) return
    previewMessage.value = errorMessage(cause)
    quality.value = null
  } finally {
    if (version === previewVersion) previewBusy.value = false
  }
}

async function scanData() {
  scanBusy.value = true
  scanMessage.value = ''
  try {
    scan.value = await studio.scanDatasets()
  } catch (cause) {
    scanMessage.value = errorMessage(cause)
  } finally {
    scanBusy.value = false
  }
}

interface IntegrityReport {
  items: { root: string; status: 'complete' | 'incomplete' | 'unknown'; reasons: string[]; cleanable: boolean; operation: 'quarantine' | 'delete' | null }[]
  revision: string
}

const report = ref<IntegrityReport | null>(null)
const statuses = computed(() => new Map(report.value?.items.map(item => [item.root, item])))
const checking = ref(false)
const integrityMessage = ref('')
const candidates = computed(() => report.value?.items.filter(item => item.cleanable) ?? [])
const cleanupPrompt = computed(() => {
  const paths = candidates.value.map(item =>
    (item.operation === 'quarantine' ? '移入隔离区   ' : '永久删除   ') + item.root)
  return ['确认清理以下目录？永久删除的内容无法恢复。', ...paths].join('\n\n')
})
const merging = ref(false)
const editing = ref(false)
const available = ref<string[]>([])
const sourcePaths = computed(() => [...new Set([...(scan.value?.datasets ?? []).map(row => row.path), ...available.value])])
const locked = computed(() => editing.value || merging.value || checking.value || deleting.value || scanBusy.value || busy.value)

function selectSaved(path: string) {
  report.value = null
  integrityMessage.value = ''
  datasetPanel.value?.select(path)
  void datasetPanel.value?.refresh()
  void scanData()
}
const statusLabel = { complete: '完整', incomplete: '不完整', unknown: '无法判定' }

function clearDataset(root: string) {
  if (scan.value) scan.value.datasets = scan.value.datasets.filter(row => row.path !== root)
  const matches = (path: unknown) => {
    const normalized = String(path ?? '').replace(/\/+$/, '')
    return normalized === root || normalized.endsWith('/' + root)
  }
  if (matches(values['dataset.root']) || matches(preview.value?.path)) {
    ++previewVersion
    preview.value = quality.value = null
    previewBusy.value = qualityBusy.value = false
    previewMessage.value = qualityMessage.value = ''
    if (matches(values['dataset.root'])) {
      values['dataset.root'] = ''
      values['dataset.split_file'] = ''
    }
    selectionCleared.value = true
  }
  void datasetPanel.value?.refresh()
}

async function checkIntegrity() {
  if (locked.value) return
  checking.value = true
  integrityMessage.value = ''
  report.value = null
  try {
    report.value = await api.post<IntegrityReport>('/dataset/integrity', {}, { silent: true, timeoutMs: 0 })
    await Promise.all([scanData(), datasetPanel.value?.refresh()])
  } catch (cause) {
    integrityMessage.value = errorMessage(cause)
  } finally {
    checking.value = false
  }
}

async function cleanup() {
  if (locked.value || !report.value || !candidates.value.length) return
  deleting.value = true
  integrityMessage.value = ''
  try {
    const result = await api.post<{ deleted: string[]; quarantined: Record<string, string> }>('/dataset/cleanup', {
      revision: report.value.revision, confirm: true,
    }, { silent: true, timeoutMs: 0 })
    result.deleted.forEach(clearDataset)
    Object.keys(result.quarantined).forEach(clearDataset)
    report.value = null
    integrityMessage.value = [
      `已清理 ${result.deleted.length} 个空采集目录。`,
      ...Object.values(result.quarantined).map(path => '已隔离到 ' + path),
    ].join('\n')
    await scanData()
  } catch (cause) {
    report.value = null
    integrityMessage.value = errorMessage(cause)
    await scanData()
  } finally {
    deleting.value = false
  }
}

async function removeDataset(item: DatasetScanEntry) {
  if (deleting.value || !item.delete_revision) return
  deleting.value = true
  scanMessage.value = ''
  try {
    await api.post('/dataset/delete', { path: item.path, revision: item.delete_revision, confirm: true }, { silent: true })
    clearDataset(item.path)
    report.value = null
    await scanData()
  } catch (cause) {
    scanMessage.value = errorMessage(cause)
  } finally {
    deleting.value = false
  }
}

function previewSelection(root: string) {
  if (!root) {
    ++previewVersion
    selectionCleared.value = true
    previewMessage.value = qualityMessage.value = ''
    preview.value = quality.value = null
    previewBusy.value = qualityBusy.value = false
    return
  }
  selectionCleared.value = false
  void loadPreview()
}

onMounted(loadPreview)
watch(() => studio.config, loadPreview)

async function start() {
  try {
    if (!String(values['dataset.repo_id'] || '').trim()) throw new Error('请填写或选择数据集 repo_id。')
    datasetPanel.value?.remember()
    await launch(collect())
  } catch (cause) {
    message.value = errorMessage(cause)
  }
}

// 独立工具按需展示，保留表单实例与互锁；收起子栏恢复完整双列。
const tool = ref('')
function visible(id: string) {
  return subCollapsed.value || !tool.value || tool.value === id
}
</script>

<template>
  <SubNav :items="[
    { group: '参数', title: '数据集参数', icon: 'config', target: '[data-layout-id=parameters]', action: () => { tool = '' }, summary: datasetSummary(values['dataset.repo_id']) || '路径与划分比例' },
    { group: '功能', title: '数据集来源', icon: 'inspect', target: '[data-layout-id=source]', action: () => { tool = 'source' }, summary: scanBusy ? '扫描中' : '选择与完整性检查' },
    { group: '功能', title: '合并数据集', icon: 'copy', target: '[data-layout-id=dataset-merge]', action: () => { tool = 'dataset-merge' }, summary: merging ? '正在合并' : '检查兼容性并另存' },
    { group: '功能', title: '修复与删除轨迹', icon: 'alert', target: '[data-layout-id=dataset-edit]', action: () => { tool = 'dataset-edit' }, summary: editing ? '正在另存' : '检查尾帧或删除单条' },
    { group: '功能', title: '数据预览', icon: 'monitor', target: '[data-layout-id=preview]', action: () => { tool = 'preview' }, summary: previewBusy ? '读取中' : '统计、特征与任务' },
    { group: '功能', title: '质量报告', icon: 'evaluate', target: '[data-layout-id=quality]', action: () => { tool = 'quality' }, summary: qualityBusy ? '分析中' : '查看质量指标' },
    { group: '功能', title: '目录结构', icon: 'inspect', target: '[data-layout-id=tree]', action: () => { tool = 'tree' }, summary: '文件与目录大小' },
  ]" />
  <PageHeader title="数据集检查" description="选择本地数据集，检查数据质量并按 episode 划分训练、验证和测试集。" />

  <div class="wide-layout">
    <FoldPanel v-panel-size data-layout-id="parameters" title="数据集参数" v-model:open="parametersOpen"
      :summary="datasetSummary(values['dataset.repo_id'])">
      <div class="panel-body">
        <DatasetFields ref="datasetPanel" :values="values" :disabled="locked" :ready="!!studio.config.dataset"
          @select="previewSelection" @loaded="available = $event.paths ?? []" />
        <p class="note inspect-hint">检查会读取当前数据并生成质量报告和划分文件。导入只传递参数，不启动训练。</p>
        <div class="form-actions">
          <span class="form-message">{{ message }}</span>
          <button class="btn" type="button" :disabled="locked || !trainingRoot" @click="openTraining">导入到模型训练</button>
          <button class="btn primary" type="button" :disabled="locked" @click="start">
            {{ busy ? '正在提交…' : '检查数据集' }}
          </button>
        </div>
      </div>
    </FoldPanel>

    <div class="wide-aside">
      <section v-panel-size data-layout-id="source" v-show="visible('source')" class="panel">
        <header class="panel-head">
          <span class="panel-title">数据集来源</span>
          <div class="source-actions">
            <button type="button" class="btn source-btn" :disabled="locked" @click="checkIntegrity">
              {{ checking ? '正在检查…' : '检查完整性' }}
            </button>
            <DeleteButton label="一键清理不完整数据集" show-label :disabled="locked || !candidates.length"
              :message="cleanupPrompt" @confirm="cleanup" />
          </div>
        </header>
        <div class="panel-body">
          <div class="scan-tools">
            <span class="note">项目 data/ 目录</span>
            <button class="btn ghost source-btn" type="button" :disabled="locked" @click="report = null; scanData()">
              {{ scanBusy ? '扫描中…' : '扫描 data 目录' }}
            </button>
          </div>
          <p v-if="integrityMessage" role="status" class="note">{{ integrityMessage }}</p>
          <div class="integrity" v-if="report">
            <p class="note">完整 {{ report.items.filter(item => item.status === 'complete').length }} / {{ report.items.length }} · 可清理 {{ candidates.length }}</p>
            <p v-if="candidates.length" class="note">仅永久删除空采集目录，其余可清理项移入 .incomplete。无法判定的目录保留。</p>
            <div v-for="item in report.items.filter(row => !scan?.datasets?.some(d => d.path === row.root))" :key="item.root" class="integrity-row">
              <span class="mono">{{ item.root }}</span><strong>{{ statusLabel[item.status] }}</strong>
              <p v-if="item.reasons.length" class="note">{{ item.reasons.join('；') }}</p>
            </div>
          </div>
          <p v-if="scanMessage" class="error-text">{{ scanMessage }}</p>

          <template v-if="scan">
            <p v-if="!scan.exists" class="note">
              项目根目录下没有 <span class="inline-code">data</span> 目录。
            </p>
            <p v-else-if="!scan.datasets?.length" class="note">
              已扫描 <span class="inline-code">data</span>，未发现包含
              <span class="inline-code">meta/info.json</span> 的数据集。
            </p>
            <div v-else class="scan-list">
              <div v-for="item in scan.datasets" :key="item.path" class="scan-item">
              <button
                class="scan-row"
                type="button"
                :disabled="locked" @click="datasetPanel?.select(item.path)"
              >
                <span class="scan-name">{{ item.name }}</span>
                <span class="scan-path mono">{{ item.path }}</span>
                <span v-if="statuses.get(item.path)" class="scan-status"
                  :class="{ 'error-text': statuses.get(item.path)?.status === 'incomplete' }">
                  {{ statusLabel[statuses.get(item.path)!.status] }}
                  <small v-if="statuses.get(item.path)?.reasons.length">{{ statuses.get(item.path)?.reasons.join('；') }}</small>
                </span>
                <span class="scan-meta">
                  {{ item.episodes ?? '—' }} episodes<template v-if="item.frames != null">
                    · {{ item.frames }} 帧</template>
                </span>
              </button>
              <DeleteButton
                v-if="item.delete_revision"
                :label="'删除数据集 ' + item.name"
                :message="`永久删除数据集文件夹「${item.path}」及其中所有文件？此操作无法撤销。`"
                :disabled="locked" @confirm="removeDataset(item)"
              />
              </div>
            </div>
          </template>
          <p v-else-if="!scanBusy" class="note">扫描后可点选数据集，也可直接在「本地路径」输入其他目录。</p>
        </div>
      </section>

      <DatasetMergeCard v-show="visible('dataset-merge')" v-model:merging="merging" :paths="sourcePaths" :disabled="locked" @merged="selectSaved" />
      <DatasetEditCard v-show="visible('dataset-edit')" v-model:editing="editing" :paths="sourcePaths" :disabled="locked" @saved="selectSaved" />

      <section v-panel-size data-layout-id="preview" v-show="visible('preview')" class="panel">
        <header class="panel-head">
          <span class="panel-title">数据预览</span>
          <button class="btn ghost preview-refresh" type="button" :disabled="previewBusy" @click="loadPreview">
            {{ previewBusy ? '读取中…' : '刷新' }}
          </button>
        </header>
        <div class="panel-body">
          <p class="preview-path mono">
            {{ selectionCleared ? '请选择其他数据集' : preview?.path || trainingRoot || '请选择数据集' }}
          </p>

          <p v-if="previewMessage" class="error-text">{{ previewMessage }}</p>
          <p v-else-if="preview && !preview.exists" class="error-text">
            {{ preview.message || '数据集不可用' }}
          </p>
          <template v-else-if="preview?.exists">
            <p v-if="preview.message" class="note preview-warning">{{ preview.message }}</p>

            <div v-if="preview.stats?.length" class="preview-stats">
              <div v-for="item in preview.stats" :key="item.label">
                <span>{{ item.label }}</span>
                <b class="mono">{{ item.value }}</b>
              </div>
            </div>

            <div v-if="preview.features?.length" class="preview-section">
              <span class="preview-label">features</span>
              <div v-for="feature in preview.features" :key="feature.key" class="feature-row">
                <code>{{ feature.key }}</code>
                <span class="feature-meta">
                  {{ feature.dtype }}<template v-if="feature.shape"> · {{ feature.shape }}</template>
                </span>
              </div>
            </div>

            <div v-if="preview.tasks?.length" class="preview-section">
              <span class="preview-label">任务</span>
              <ul class="task-list">
                <li v-for="(task, index) in preview.tasks" :key="index">{{ task }}</li>
              </ul>
            </div>
          </template>
          <p v-else class="note">正在读取数据集…</p>
        </div>
      </section>

      <QualityPanel v-show="visible('quality')"
        :data="quality"
        :busy="qualityBusy"
        :message="qualityMessage"
        @refresh="loadQuality()"
      />

      <section v-panel-size data-layout-id="tree" v-show="visible('tree')" class="panel">
        <header class="panel-head">
          <span class="panel-title">目录结构</span>
          <span v-if="preview?.truncated" class="tag" data-kind="shared">已截断</span>
        </header>
        <div class="panel-body tree-body">
          <div v-if="flatTree.length" class="tree">
            <div
              v-for="(node, index) in flatTree"
              :key="index"
              class="tree-row"
              :style="{ paddingLeft: `${node.depth * 14}px` }"
            >
              <span class="tree-icon" :data-type="node.type">{{ node.type === 'dir' ? '▸' : '·' }}</span>
              <span class="tree-name" :class="{ 'tree-dir': node.type === 'dir' }">{{ node.name }}</span>
              <span v-if="node.type === 'file'" class="tree-size mono">{{ formatSize(node.size) }}</span>
            </div>
          </div>
          <p v-else class="note">暂无目录内容。</p>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.integrity { display: grid; gap: 9px; margin-bottom: 14px; padding-bottom: 14px; border-bottom: 1px solid var(--line); }
.integrity .note { overflow-wrap: anywhere; white-space: pre-line; }
.integrity-row { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 12px; font-size: 12px; overflow-wrap: anywhere; }
.integrity-row p { flex-basis: 100%; }
.source-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.source-btn {
  min-height: 28px;
  padding: 5px 9px;
  font-size: 11.5px;
}

.scan-tools { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.scan-status { grid-column: 1 / -1; font-size: 11px; overflow-wrap: anywhere; }
.scan-status small { display: block; font-size: inherit; }
.inspect-hint { margin-top: 16px; }
.panel-head, .form-actions { flex-wrap: wrap; }
.source-actions { margin-left: auto; justify-content: flex-end; }

.scan-list {
  display: grid;
  gap: 6px;
}

.scan-item { display: flex; align-items: center; gap: 6px; min-width: 0; }
.scan-row {
  display: grid;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 2px 12px;
  width: 100%;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: var(--bone);
  text-align: left;
  cursor: pointer;
  transition: border-color 150ms ease, background 150ms ease;
}

.scan-row:hover {
  border-color: var(--clay);
  background: var(--paper);
}

.scan-name {
  overflow-wrap: anywhere;
  grid-column: 1;
  grid-row: 1;
  font-size: 12.5px;
  font-weight: 560;
}

.scan-path {
  grid-column: 1;
  grid-row: 2;
  overflow: hidden;
  color: var(--muted);
  font-size: 10.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.scan-meta {
  grid-column: 2;
  grid-row: 1 / span 2;
  align-self: center;
  color: var(--muted);
  font-size: 10.5px;
  white-space: nowrap;
}

.preview-refresh {
  padding: 6px 10px;
  font-size: 12px;
}

.preview-path {
  margin-bottom: 12px;
  overflow-wrap: anywhere;
  color: var(--muted);
}

.preview-warning {
  margin-bottom: 10px;
}

.preview-stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
  margin-bottom: 16px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
}

.preview-stats > div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
}

.preview-stats span {
  color: var(--muted);
}

.preview-stats b {
  font-weight: 540;
}

.preview-section {
  margin-top: 14px;
}

.preview-label {
  display: block;
  margin-bottom: 7px;
  color: var(--muted);
  font-size: 11px;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.feature-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 5px 0;
  border-bottom: 1px solid var(--line);
  font-size: 11.5px;
}

.feature-row:last-child {
  border-bottom: 0;
}

.feature-row code {
  overflow: hidden;
  color: var(--ink-soft);
  font-family: var(--font-mono);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.feature-meta {
  flex: none;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10.5px;
}

.task-list {
  margin: 0;
  padding-left: 17px;
  color: var(--ink-soft);
  font-size: 12px;
  line-height: 1.7;
}

.tree-body {
  max-height: 420px;
  overflow: auto;
}

.tree-row {
  display: flex;
  align-items: baseline;
  gap: 7px;
  padding-top: 4px;
  padding-bottom: 4px;
  font-size: 11.5px;
}

.tree-icon {
  flex: none;
  width: 10px;
  color: var(--muted);
  font-size: 9px;
}

.tree-icon[data-type='dir'] {
  color: var(--clay);
}

.tree-name {
  overflow: hidden;
  color: var(--ink-soft);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tree-dir {
  color: var(--ink);
  font-weight: 540;
}

.tree-size {
  margin-left: auto;
  flex: none;
  color: var(--muted);
  font-size: 10.5px;
}
</style>
