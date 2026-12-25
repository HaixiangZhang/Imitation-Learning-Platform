<script setup lang="ts">
import { computed, ref } from 'vue'
import ModelDirectoryGuide from './ModelDirectoryGuide.vue'
import { openModelsFolder } from '../api/models'
import { errorMessage } from '../lib/format'
import type { ModelCandidate } from '../api/types/model'

const props = defineProps<{
  id: string
  policy?: string
  modelsDir?: string
  expected?: string | null
  label: string
  placeholder: string
  candidates: ModelCandidate[]
  scanning: boolean
  disabled: boolean
  error: string
}>()
const path = defineModel<string>({ required: true })
const emit = defineEmits<{ scan: []; saved: [] }>()
const opened = ref(false)
const model = computed(() => props.id === 'policy.pretrained')
const available = computed(() => props.candidates.filter(item => item.status === 'ok').length)

const opening = ref(false)
const folderError = ref('')
async function openFolder() {
  if (opening.value) return
  opening.value = true
  folderError.value = ''
  try {
    await openModelsFolder()
  } catch (cause) {
    folderError.value = errorMessage(cause)
  } finally {
    opening.value = false
  }
}

function choose(item: ModelCandidate) {
  if (item.status !== 'ok' || props.disabled) return
  path.value = item.path
  opened.value = false
}
</script>

<template>
  <div class="train-path">
    <div class="path-head">
      <label class="field-label" :for="id">{{ label }}</label>
      <button type="button" class="scan" :disabled="disabled || scanning" @click="opened = true; emit('scan')">
        {{ scanning ? '扫描中…' : model ? '扫描底模' : '扫描权重' }}
      </button>
    </div>
    <div class="path-entry">
      <input :id="id" v-model="path" type="text" :placeholder="placeholder" :disabled="disabled" spellcheck="false" class="input" />
      <button type="button" class="toggle" :aria-controls="id + '-paths'" :aria-expanded="opened"
        :aria-label="model ? '选择底模' : '选择恢复权重'" :disabled="disabled" @click="opened = !opened">
        {{ available }} 通过快检 <span aria-hidden="true">{{ opened ? '⌃' : '⌄' }}</span>
      </button>
    </div>
    <div v-if="model" class="folder-guide">
      <details>
        <summary>模型目录结构建议</summary>
        <ModelDirectoryGuide :key="path" :selected="path" :disabled="disabled || scanning" @saved="emit('saved')" :policy="policy" :expected="expected" :models-dir="modelsDir" />
      </details>
      <button class="scan" type="button" :disabled="opening" title="在运行 Studio 的电脑上打开 models/" @click="openFolder">
        {{ opening ? '打开中…' : '打开文件夹' }}
      </button>
    </div>
    <p v-if="folderError" class="error-text" role="alert">{{ folderError }}</p>
    <p v-if="error" class="error-text">{{ error }}</p>
    <div v-show="opened" :id="id + '-paths'" class="choices">
      <span v-if="scanning" class="note">正在读取本地目录…</span>
      <span v-else-if="!candidates.length" class="note">
        {{ error ? '可手动填写路径或重试。' : model ? 'models/ 下未发现底模。' : '未发现当前策略的恢复权重。' }}
      </span>
      <button v-for="item in scanning ? [] : candidates" :key="item.path" type="button" class="choice"
        :disabled="disabled || item.status !== 'ok'" @click="choose(item)">
        <strong v-if="item.latest">{{ item.latest }}</strong>
        <span class="mono">{{ item.path }}</span>
        <span :class="item.status === 'ok' ? 'ok' : 'bad'">{{ item.status !== 'ok' ? '不可用' : item.warning ? '需检查依赖' : '可用' }}</span>
        <small>{{ item.detail }}</small>
      </button>
    </div>
  </div>
</template>

<style scoped>
.train-path { display: grid; gap: 6px; min-width: 0; overflow-wrap: anywhere; }
.path-head, .path-entry { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.scan, .toggle { color: var(--ink-soft); font-size: 12px; background: none; border: 0; padding: 2px 0; }
.scan:hover, .toggle:hover { color: var(--clay); }
.path-entry { background: var(--paper); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); }
.path-entry:focus-within { border-color: var(--clay); }
.path-entry input { min-width: 0; border: 0; min-height: 36px; }
.toggle { flex: none; border-left: 1px solid var(--line); padding: 2px 10px; }
.folder-guide { display: flex; align-items: baseline; flex-wrap: wrap; justify-content: space-between; gap: 6px; font-size: 12px; color: var(--ink-soft); }
.folder-guide details { min-width: 0; }
.folder-guide details[open] { flex-basis: 100%; }
.folder-guide summary { cursor: pointer; }
.folder-guide summary:hover { color: var(--clay); }
.choices { border: 1px solid var(--line); border-radius: var(--radius-sm); padding: 4px; max-height: 220px; overflow: auto; }
.choices > .note { display: block; padding: 7px; }
.choice { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 4px 10px; padding: 9px; width: 100%; background: transparent; border: 0; text-align: left; font-size: 12px; }
.choice + .choice { border-top: 1px solid var(--line); }
.choice:not(:disabled):hover { background: var(--bone); }
.choice:disabled { opacity: 1; }
.choice strong { grid-column: 1 / -1; color: var(--clay); }
.choice small { grid-column: 1 / -1; font-size: 11.5px; color: var(--muted); }
.ok { color: var(--sage); }
.bad { color: var(--danger); }
</style>
