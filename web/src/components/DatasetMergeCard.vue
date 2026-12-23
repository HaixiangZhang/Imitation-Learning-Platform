<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '../api/client'
import { errorMessage } from '../lib/format'
import FoldPanel from './FoldPanel.vue'
import RecordHistoryInput from './RecordHistoryInput.vue'

interface MergeReport {
  first: string
  second: string
  output: string
  episodes: number
  frames: number
  fps: number
  revision: string
}

const props = defineProps<{ paths: string[]; disabled: boolean }>()
const emit = defineEmits<{ merged: [path: string] }>()
const merging = defineModel<boolean>('merging', { required: true })
const open = ref(true)
const first = ref('')
const second = ref('')
const output = ref('')
const checking = ref(false)
const report = ref<MergeReport | null>(null)
const saved = ref('')
const error = ref('')
const locked = computed(() => props.disabled || merging.value)
const duplicate = computed(() => first.value.trim() && first.value.trim() === second.value.trim())
const ready = computed(() => first.value.trim() && second.value.trim() && output.value.trim() && !duplicate.value)
const options = { silent: true, timeoutMs: 0 }
let version = 0

watch([first, second, output], () => {
  version++
  report.value = null
  saved.value = error.value = ''
}, { flush: 'sync' })

function requestBody() {
  return { first: first.value.trim(), second: second.value.trim(), output: output.value.trim() }
}

async function check() {
  if (!ready.value || locked.value || checking.value) return
  const request = version
  report.value = null
  checking.value = true
  error.value = ''
  try {
    const result = await api.post<MergeReport>('/dataset/merge/check', requestBody(), options)
    if (request === version) report.value = result
  } catch (cause) {
    if (request === version) error.value = errorMessage(cause)
  } finally {
    checking.value = false
  }
}

async function merge() {
  if (!report.value?.revision || locked.value || checking.value) return
  const revision = report.value.revision
  report.value = null
  merging.value = true
  try {
    const result = await api.post<MergeReport>('/dataset/merge', {
      ...requestBody(), revision, confirm: true,
    }, options)
    saved.value = result.output
    emit('merged', result.output)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    merging.value = false
  }
}
</script>

<template>
  <FoldPanel v-panel-size data-layout-id="dataset-merge" title="合并数据集" v-model:open="open"
    :summary="merging ? '合并中…' : saved ? '已保存' : report ? '检查通过' : ''">
    <div class="panel-body">
      <p class="note">按 A、B 顺序合并轨迹，另存为新数据集。两份原数据保持不变。</p>
      <div class="sources">
        <div class="field">
          <label class="field-label" for="merge-first">数据集 A 路径</label>
          <RecordHistoryInput id="merge-first" label="数据集 A 路径" v-model="first" :options="paths"
            :disabled="locked" read-only-list placeholder="输入或选择本地目录" empty-text="请先扫描 data 目录或直接输入路径" />
        </div>
        <div class="field">
          <label class="field-label" for="merge-second">数据集 B 路径</label>
          <RecordHistoryInput id="merge-second" label="数据集 B 路径" v-model="second" :options="paths"
            :disabled="locked" read-only-list placeholder="输入或选择本地目录" empty-text="请先扫描 data 目录或直接输入路径" />
        </div>
      </div>
      <div class="field">
        <label class="field-label" for="merge-output">输出名称或路径</label>
        <input id="merge-output" v-model="output" :disabled="locked" placeholder="例如 pick_place_merged"
          aria-describedby="merge-hint" spellcheck="false" />
        <span id="merge-hint" class="field-hint">只填名称时保存到 data/recordings/。也可指定项目 data/ 下的新目录。</span>
      </div>
      <p v-if="duplicate || error" role="alert" class="error-text">{{ duplicate ? '请选择两个不同的数据集。' : error }}</p>
      <div v-if="report || saved" role="status" class="result">
        <strong v-if="report">检查通过 · {{ report.episodes }} 条轨迹 · {{ report.frames }} 帧 · {{ report.fps }} FPS</strong>
        <strong v-else>合并完成，已另存为新数据集</strong>
        <span class="mono">{{ saved || report?.output }}</span>
      </div>
      <div class="form-actions">
        <button class="btn" type="button" :disabled="locked || !ready || checking || !!saved" @click="check">
          {{ checking ? '正在检查…' : '检查可行性' }}
        </button>
        <button class="btn primary" type="button" :disabled="locked || !report?.revision" @click="merge">
          {{ merging ? '合并中…' : '合并并另存' }}
        </button>
      </div>
    </div>
  </FoldPanel>
</template>

<style scoped>
.panel-body { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; }
.sources { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); gap: 12px; }
.result { display: grid; gap: 5px; font-size: 12px; color: var(--ink-soft); }
.result, .error-text { overflow-wrap: anywhere; }
.form-actions { flex-wrap: wrap; justify-content: flex-end; margin-top: 0; }
</style>
