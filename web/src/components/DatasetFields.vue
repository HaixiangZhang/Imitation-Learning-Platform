<script lang="ts">
import type { FieldSpec } from '../lib/config'

export const datasetFields: FieldSpec[] = [
  { key: 'dataset.repo_id', blank: true, label: '数据集 repo_id' },
  { key: 'dataset.root', blank: true, label: '本地路径' },
  { key: 'dataset.train_fraction', label: '训练比例', type: 'number' },
  { key: 'dataset.val_fraction', label: '验证比例', type: 'number' },
  { key: 'dataset.split_file', blank: true, label: '固定划分文件', wide: true, placeholder: '可选，填写 split.json 路径' },
]
const storageKey = 'studio.dataset.repo-history'
</script>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useStudio } from '../stores/studio'
import { api } from '../api/client'
import { errorMessage } from '../lib/format'
import ConfigForm from './ConfigForm.vue'
import RecordHistoryInput from './RecordHistoryInput.vue'

interface Entry {
  revision: string
  settings: { repo_id?: string; train_fraction?: number; val_fraction?: number; split_file?: string | null }
}
interface AvailableDatasets {
  paths: string[]
  entries?: Record<string, Entry>
  inference?: { root?: string; checkpoints?: Record<string, string>; urls?: string[]; url?: string }
}
const studio = useStudio()
const props = defineProps<{
  hideFractions?: boolean
  values: Record<string, any>
  disabled: boolean
  ready: boolean
}>()
const emit = defineEmits<{ select: [root: string]; loaded: [data: AvailableDatasets] }>()
const roots = ref<string[]>([])
const entries = ref<Record<string, Entry>>({})
const repos = ref<string[]>([])
const notice = ref('')
const loading = ref(false)
const deleting = ref(false)
const fixed = computed(() => Boolean(String(props.values['dataset.split_file'] || '').trim()))
const remainder = computed(() => {
  const train = Number(props.values['dataset.train_fraction'])
  const val = Number(props.values['dataset.val_fraction'])
  return train > 0 && val > 0 && train + val < 1
    ? '剩余约 ' + Number(((1 - train - val) * 100).toFixed(2)) + '% 用于测试，按整集划分。'
    : '两项比例须为正数，合计小于 1。'
})

function saveRepos(next: string[]) {
  repos.value = next
  try { localStorage.setItem(storageKey, JSON.stringify(next)) }
  catch { notice.value = '浏览器无法保存 repo_id 历史。' }
}
function remember() {
  const id = String(props.values['dataset.repo_id'] || '').trim()
  if (id) saveRepos([id, ...repos.value.filter(item => item !== id)].slice(0, 50))
}
function removeRepo(id: string) {
  saveRepos(repos.value.filter(item => item !== id))
  if (props.values['dataset.repo_id'] === id) props.values['dataset.repo_id'] = ''
}
function setRoot(root: string) {
  if (root !== props.values['dataset.root']) {
    props.values['dataset.split_file'] = ''
    // 隐藏的比例不能从上一个数据集沿用。手输历史路径也按同一记录恢复。
    if (props.hideFractions) {
      const settings = entries.value[root.trim()]?.settings
      for (const key of ['train_fraction', 'val_fraction'] as const) {
        if ('dataset.' + key in props.values) {
          props.values['dataset.' + key] = settings?.[key] ?? studio.config.dataset?.[key] ?? ''
        }
      }
    }
  }
  props.values['dataset.root'] = root
}
function select(root: string) {
  setRoot(root)
  const settings = entries.value[root]?.settings
  if (settings) {
    for (const key of ['repo_id', 'train_fraction', 'val_fraction', 'split_file'] as const) {
      if (settings[key] !== undefined && 'dataset.' + key in props.values) props.values['dataset.' + key] = settings[key] ?? ''
    }
  }
  emit('select', root)
}

let version = 0
async function refresh() {
  const request = ++version
  loading.value = true
  notice.value = ''
  try {
    const data = await api.get<AvailableDatasets>('/dataset/available', { silent: true })
    if (request !== version) return
    roots.value = data.paths ?? []
    entries.value = data.entries ?? {}
    emit('loaded', data)
  } catch (cause) {
    if (request !== version) return
    emit('loaded', { paths: [] })
    notice.value = '读取路径失败，可手动输入。' + errorMessage(cause)
  } finally {
    if (request === version) loading.value = false
  }
}
async function forget(path: string) {
  deleting.value = true
  try {
    await api.post('/dataset/history/delete', { path, revision: entries.value[path].revision, confirm: true }, { silent: true })
    delete entries.value[path]
    roots.value = roots.value.filter(item => item !== path)
    if (props.values['dataset.root'] === path) {
      setRoot('')
      emit('select', '')
    }
  } catch (cause) {
    notice.value = errorMessage(cause)
  } finally {
    deleting.value = false
  }
}

let initialized = false
watch(() => props.ready, ready => {
  if (!ready || initialized) return
  initialized = true
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) ?? 'null')
    if (Array.isArray(saved)) repos.value = saved.filter(item => typeof item === 'string')
    else remember()
  } catch { remember() }
  void refresh()
}, { immediate: true })

defineExpose({ refresh, remember, select })
</script>

<template>
  <div class="dataset-fields">
    <div class="field">
      <label class="field-label" for="dataset.repo_id">数据集 repo_id</label>
      <RecordHistoryInput id="dataset.repo_id" label="数据集 repo_id" v-model="values['dataset.repo_id']"
        :options="repos" placeholder="填写或选择数据集标识" empty-text="填写标识后自动记录"
        :disabled="disabled" @change="remember" @select="remember" @remove="removeRepo" />
      <span class="field-hint">LeRobot 用它标识数据集。指定本地路径时从该目录读取，留空路径时按标识查找缓存。</span>
    </div>
    <div class="field">
      <label class="field-label" for="dataset.root">本地路径</label>
      <RecordHistoryInput id="dataset.root" label="本地路径" :model-value="values['dataset.root']"
        :options="roots" :disabled="disabled || deleting" :empty-text="loading ? '读取中…' : '暂无记录，请先检查数据集'"
        placeholder="填写或选择本地目录" @change="emit('select', String(values['dataset.root'] || '').trim())"
        @update:model-value="setRoot" @select="select" @remove="forget" />
      <span v-if="notice" role="status" class="error-text">{{ notice }}</span>
    </div>
    <div v-if="!hideFractions" class="split">
      <ConfigForm :fields="datasetFields.slice(2, 4)" :values="values" :disabled="disabled || fixed" />
      <span class="field-hint">{{ fixed ? '优先使用固定划分文件，比例不参与计算。' : remainder }}</span>
    </div>
    <ConfigForm :fields="datasetFields.slice(4)" :values="values" :disabled="disabled" />
  </div>
</template>

<style scoped>
.dataset-fields { display: grid; gap: 15px; grid-template-columns: minmax(0, 1fr); }
.field, .split { min-width: 0; }
.split { display: grid; gap: 6px; }
.dataset-fields :deep(input) { width: 100%; min-width: 0; }
</style>
