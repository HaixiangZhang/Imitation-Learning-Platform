<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '../api/client'
import { errorMessage } from '../lib/format'
import DeleteButton from './DeleteButton.vue'
import FoldPanel from './FoldPanel.vue'
import RecordHistoryInput from './RecordHistoryInput.vue'

type Operation = 'repair' | 'delete'
interface EditReport {
  source: string
  operation: Operation
  episode: number | null
  output: string
  episodes: number
  frames: number
  fps: number
  status: 'ready' | 'clean' | 'blocked'
  issues: string[]
  revision: string
}

const props = defineProps<{ paths: string[]; disabled: boolean }>()
const emit = defineEmits<{ saved: [path: string] }>()
const editing = defineModel<boolean>('editing', { required: true })
const open = ref(true)
const source = ref('')
const output = ref('')
const operation = ref<Operation>('repair')
const episode = ref<number | ''>('')
const checking = ref(false)
const report = ref<EditReport | null>(null)
const error = ref('')
const saved = ref(false)
const deleting = computed(() => operation.value === 'delete')
const validNumber = computed(() => Number.isSafeInteger(episode.value) && Number(episode.value) > 0)
const locked = computed(() => props.disabled || editing.value)
const canCheck = computed(() => !locked.value && !checking.value && !!source.value.trim() &&
  (!deleting.value || validNumber.value))
const canSave = computed(() => canCheck.value && report.value?.status === 'ready' && !!report.value.revision)
const summary = computed(() => {
  if (editing.value) return '正在另存…'
  if (checking.value) return '正在检查…'
  if (saved.value) return '已另存为新数据集'
  if (!report.value) return ''
  if (report.value.status === 'clean') return '未发现需要修复的重录尾帧'
  if (report.value.status === 'blocked') return '暂无法执行'
  return deleting.value ? '可以删除指定轨迹' : '可修复疑似重录尾帧'
})
const options = { silent: true, timeoutMs: 0 }
let version = 0

watch([source, output, operation, episode], () => {
  version++
  report.value = null
  error.value = ''
  saved.value = false
}, { flush: 'sync' })

function body() {
  return {
    source: source.value.trim(), operation: operation.value, output: output.value.trim(),
    ...(deleting.value ? { episode: episode.value } : {}),
  }
}

async function check() {
  if (!canCheck.value) return
  const request = version
  report.value = null
  checking.value = true
  error.value = ''
  try {
    const result = await api.post<EditReport>('/dataset/edit/check', body(), options)
    if (request === version) report.value = result
  } catch (cause) {
    if (request === version) error.value = errorMessage(cause)
  } finally {
    checking.value = false
  }
}

async function save() {
  if (!canSave.value || !report.value || saved.value) return
  const revision = report.value.revision
  report.value = null
  editing.value = true
  try {
    const result = await api.post<EditReport>('/dataset/edit', { ...body(), revision, confirm: true }, options)
    saved.value = true
    report.value = result
    emit('saved', result.output)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    editing.value = false
  }
}
</script>

<template>
  <FoldPanel v-panel-size data-layout-id="dataset-edit" title="修复与删除轨迹" v-model:open="open" :summary="summary">
    <div class="panel-body">
      <p class="note">只保存新副本，原数据集保持不变。</p>
      <div class="field">
        <label class="field-label" for="edit-source">源数据集路径</label>
        <RecordHistoryInput id="edit-source" label="源数据集路径" v-model="source" :options="paths"
          read-only-list :disabled="locked" placeholder="输入或选择本地目录" empty-text="请先扫描 data 目录或直接输入路径" />
      </div>
      <div class="controls">
        <div class="field">
          <label class="field-label" for="edit-operation">轨迹操作</label>
          <select id="edit-operation" v-model="operation" :disabled="locked">
            <option value="repair">修复重录残留</option>
            <option value="delete">删除单条轨迹</option>
          </select>
        </div>
        <div v-if="deleting" class="field">
          <label class="field-label" for="edit-episode">轨迹序号（从 1 开始）</label>
          <input id="edit-episode" type="number" min="1" step="1" v-model.number="episode" :disabled="locked"
            placeholder="例如 2" />
          <span class="field-hint" v-if="episode !== '' && !validNumber">请输入大于 0 的整数</span>
        </div>
      </div>
      <div class="field">
        <label class="field-label" for="edit-output">另存名称或路径（可选）</label>
        <input id="edit-output" v-model="output" :disabled="locked" spellcheck="false"
          :placeholder="deleting ? '留空自动追加 _without_序号' : '留空自动追加 _repaired'" />
        <span class="field-hint">默认保存到 data/recordings/，也可指定项目 data/ 下的新目录。</span>
      </div>
      <p v-if="error" class="error-text" role="alert">{{ error }}</p>
      <div v-if="summary" role="status" class="result">
        <strong>{{ summary }}</strong>
        <template v-if="report">
          <span v-if="report.episodes">{{ report.episodes }} 条轨迹 · {{ report.frames }} 帧 · {{ report.fps }} FPS</span>
          <span v-if="report.status !== 'clean'" class="mono">{{ report.output }}</span>
          <template v-if="!saved">
            <span v-for="(issue, index) in report.issues" :key="index">{{ issue }}</span>
            <span v-if="!deleting && report.status === 'ready'">请对照重录历史核实上述轨迹，确认后将裁去多余尾帧。</span>
          </template>
        </template>
      </div>
      <div v-if="!saved" class="form-actions">
        <button class="btn" type="button" :disabled="!canCheck" @click="check">
          {{ deleting ? '检查删除影响' : '检查是否可修复' }}
        </button>
        <button v-if="!deleting" class="btn primary" type="button" :disabled="!canSave" @click="save">修复并另存</button>
        <template v-else-if="report?.status === 'ready'">
          <span>删除第 {{ report.episode }} 条并另存</span>
          <DeleteButton :disabled="!canSave" :label="`删除第 ${report.episode} 条轨迹并另存`"
            :message="`确认仅在副本中删除第 ${report.episode} 条轨迹？\n原数据集保持不变：${report.source}\n另存为：${report.output}`"
            @confirm="save" />
        </template>
      </div>
    </div>
  </FoldPanel>
</template>

<style scoped>
.panel-body { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; }
.controls { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 200px), 1fr)); gap: 12px; }
.result { display: grid; gap: 5px; font-size: 12px; color: var(--ink-soft); }
.result, .error-text { overflow-wrap: anywhere; }
.form-actions { flex-wrap: wrap; align-items: center; justify-content: flex-end; margin-top: 0; }
</style>
