<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import { api } from '../api/client'
import type { DatasetPreview, DatasetPreviewNode, DatasetScan } from '../api/types'
import type { DatasetQuality } from '../api/types/quality'
import ConfigForm from '../components/ConfigForm.vue'
import PageHeader from '../components/PageHeader.vue'
import QualityPanel from '../components/QualityPanel.vue'
import { useExperiment } from '../composables/useExperiment'
import { errorMessage, formatValue } from '../lib/format'
import { getByPath, useConfigForm, type FieldSpec } from '../lib/config'

const fields: FieldSpec[] = [
  { key: 'dataset.repo_id', label: '数据集 repo_id', placeholder: 'local/pick_place' },
  { key: 'dataset.root', label: '本地路径', placeholder: 'data/recordings/pick_place' },
  {
    key: 'dataset.train_fraction',
    label: '训练比例',
    type: 'number',
    help: '没有固定 split 文件时使用。',
  },
  { key: 'dataset.val_fraction', label: '验证比例', type: 'number' },
  {
    key: 'dataset.split_file',
    label: '固定划分文件',
    wide: true,
    placeholder: '留空则按上面的比例划分',
    help: '固定 split 后，训练、推理和评估都读取同一份划分。',
  },
]

const { studio, busy, message, validate, launch } = useExperiment('inspect')
const { values, collect } = useConfigForm(fields, computed(() => studio.config))

const preview = ref<DatasetPreview | null>(null)
const previewBusy = ref(false)
const previewMessage = ref('')
const quality = ref<DatasetQuality | null>(null)
const qualityBusy = ref(false)
const qualityMessage = ref('')
const scan = ref<DatasetScan | null>(null)
const scanBusy = ref(false)
const scanMessage = ref('')
const manualOpen = ref(false)
const manualPath = ref('')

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

async function loadQuality() {
  const path = preview.value?.path || ''
  if (!path) {
    quality.value = null
    return
  }
  qualityBusy.value = true
  qualityMessage.value = ''
  try {
    const query = new URLSearchParams({ path, policy: studio.policy })
    quality.value = await api.get<DatasetQuality>(`/dataset/quality?${query.toString()}`)
  } catch (cause) {
    qualityMessage.value = errorMessage(cause)
  } finally {
    qualityBusy.value = false
  }
}

async function loadPreview() {
  previewBusy.value = true
  previewMessage.value = ''
  try {
    const changes = collect()
    const root =
      (changes['dataset.root'] as string | undefined) ||
      (getByPath(studio.config, 'dataset.root') as string | undefined) ||
      undefined
    preview.value = await studio.datasetPreview({ policy: studio.policy, root })
    await loadQuality()
  } catch (cause) {
    previewMessage.value = errorMessage(cause)
    quality.value = null
  } finally {
    previewBusy.value = false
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

function toggleManual() {
  manualOpen.value = !manualOpen.value
  if (manualOpen.value) manualPath.value = String(values['dataset.root'] || '')
}

function useDataset(path: string) {
  values['dataset.root'] = path
  manualOpen.value = false
  scanMessage.value = ''
  loadPreview()
}

function importManual() {
  const path = manualPath.value.trim()
  if (!path) {
    scanMessage.value = '请填写数据集文件夹路径。'
    return
  }
  useDataset(path)
}

onMounted(loadPreview)
watch(() => studio.config, loadPreview)

async function start() {
  try {
    await launch(collect())
  } catch (cause) {
    message.value = errorMessage(cause)
  }
}

async function check() {
  const config = await validate(collect())
  if (config) await loadPreview()
}
</script>

<template>
  <PageHeader
    title="数据集检查"
    description="读取真实 LeRobotDataset，检查 features，并生成可复现的 episode 划分。"
  />

  <div class="wide-layout">
    <section class="panel">
      <header class="panel-head">
        <span class="panel-title">数据集参数</span>
        <span class="tag" data-kind="shared">共用配置</span>
      </header>
      <div class="panel-body">
        <ConfigForm :fields="fields" :values="values" :disabled="busy" />
        <div class="form-actions">
          <span class="form-message">{{ message }}</span>
          <button class="btn" type="button" :disabled="busy" @click="check">校验配置</button>
          <button class="btn primary" type="button" :disabled="busy" @click="start">
            {{ busy ? '正在提交…' : '检查数据集' }}
          </button>
        </div>
      </div>
    </section>

    <div class="wide-aside">
      <section class="panel">
        <header class="panel-head">
          <span class="panel-title">数据集来源</span>
          <div class="source-actions">
            <button class="btn ghost source-btn" type="button" :disabled="scanBusy" @click="scanData">
              {{ scanBusy ? '扫描中…' : '扫描 data 目录' }}
            </button>
            <button class="btn ghost source-btn" type="button" @click="toggleManual">
              手动导入文件夹
            </button>
          </div>
        </header>
        <div class="panel-body">
          <div v-if="manualOpen" class="manual-row">
            <input
              v-model="manualPath"
              class="manual-input"
              placeholder="输入本机路径，例如 data/recordings/pick_place"
              @keyup.enter="importManual"
            />
            <button class="btn" type="button" @click="importManual">导入</button>
          </div>

          <p v-if="scanMessage" class="error-text">{{ scanMessage }}</p>

          <template v-if="scan">
            <p v-if="!scan.exists" class="note">
              项目根目录下没有 <span class="inline-code">data</span> 目录。
            </p>
            <p v-else-if="!scan.datasets.length" class="note">
              已扫描 <span class="inline-code">data</span>，未发现包含
              <span class="inline-code">meta/info.json</span> 的数据集。
            </p>
            <div v-else class="scan-list">
              <button
                v-for="item in scan.datasets"
                :key="item.path"
                class="scan-row"
                type="button"
                @click="useDataset(item.path)"
              >
                <span class="scan-name">{{ item.name }}</span>
                <span class="scan-path mono">{{ item.path }}</span>
                <span class="scan-meta">
                  {{ item.episodes ?? '—' }} episodes<template v-if="item.frames != null">
                    · {{ item.frames }} 帧</template>
                </span>
              </button>
            </div>
          </template>
          <p v-else-if="!manualOpen" class="note">
            扫描项目根目录下的 data 目录，或手动输入数据集文件夹路径。
          </p>
        </div>
      </section>

      <section class="panel">
        <header class="panel-head">
          <span class="panel-title">数据预览</span>
          <button class="btn ghost preview-refresh" type="button" :disabled="previewBusy" @click="loadPreview">
            {{ previewBusy ? '读取中…' : '刷新' }}
          </button>
        </header>
        <div class="panel-body">
          <p class="preview-path mono">
            {{ preview?.path || formatValue(getByPath(studio.config, 'dataset.root')) }}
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

      <QualityPanel
        :data="quality"
        :busy="qualityBusy"
        :message="qualityMessage"
        @refresh="loadQuality"
      />

      <section class="panel">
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

.manual-row {
  display: flex;
  gap: 8px;
  margin-bottom: 10px;
}

.manual-input {
  flex: 1;
  min-width: 0;
  min-height: 36px;
  padding: 8px 10px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-sm);
  background: white;
  color: var(--ink);
  font-size: 12px;
}

.manual-input:focus {
  border-color: var(--clay);
  outline: none;
  box-shadow: 0 0 0 3px rgba(184, 92, 56, 0.12);
}

.scan-list {
  display: grid;
  gap: 6px;
}

.scan-row {
  display: grid;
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
  background: white;
}

.scan-name {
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
