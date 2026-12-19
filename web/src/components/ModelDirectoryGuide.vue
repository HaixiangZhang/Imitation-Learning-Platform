<script setup lang="ts">
import { computed, ref } from 'vue'
import { saveModelDependency } from '../api/models'
import { errorMessage } from '../lib/format'

const props = defineProps<{ policy?: string; expected?: string | null; modelsDir?: string; selected: string; disabled: boolean }>()
const emit = defineEmits<{ saved: [] }>()
const vision = 'SmolVLM2-500M-Video-Instruct'
const base = computed(() => props.expected || (props.policy === 'smolvla' ? 'models/smolvla_base' : ''))
const dependency = computed(() => props.modelsDir ? props.modelsDir + '/' + vision : 'models/' + vision)
const draft = ref('')
const saving = ref(false)
const notice = ref('')
async function save() {
  if (!props.selected.trim() || !draft.value.trim() || saving.value) return
  saving.value = true
  notice.value = ''
  try {
    const result = await saveModelDependency(props.selected.trim(), draft.value.trim())
    draft.value = result.path
    notice.value = result.backup ? '两处路径已同步。原文件备份在 ' + result.backup : '两处路径均已匹配。'
    emit('saved')
  } catch (cause) {
    notice.value = errorMessage(cause)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="guide">
    <p v-if="policy === 'bc' || policy === 'act'">当前策略可从零训练，底模路径留空即可。</p>
    <template v-else>
      <strong>在工作站上打开项目的 models 文件夹</strong>
      <code v-if="modelsDir" class="path">{{ modelsDir }}/</code>
      <p v-if="policy === 'smolvla'">把两个完整文件夹并排放在这里。下图只列关键文件，其他文件也要保留。</p>
      <p v-else>将完整底模文件夹放在这里，直接包含配置和权重，避免嵌套同名文件夹。</p>
      <div class="tree">
        <b>models/</b>
        <div class="branch">
          <div class="folder"><code>{{ base.replace(/^models\//, '') || '策略目录' }}/</code><span>训练选这个</span></div>
          <div class="files">
            <code>config.json</code>
            <code v-if="policy === 'smolvla'">policy_preprocessor.json</code>
            <code>{{ policy === 'smolvla' ? 'model.safetensors' : '权重文件或全部分片' }}</code>
          </div>
        </div>
        <div v-if="policy === 'smolvla'" class="branch">
          <div class="folder"><code>{{ vision }}/</code><span>视觉模型与分词器</span></div>
          <div class="files">
            <code>config.json</code>
            <code>tokenizer.json</code>
            <code>preprocessor_config.json</code>
            <code>model.safetensors</code>
          </div>
        </div>
      </div>
      <p v-if="base">「底模路径」填写 <code>{{ base }}</code></p>
      <template v-if="policy === 'smolvla'">
        <strong class="step">让底模读取本地配套模型</strong>
        <p>先在「底模路径」选中 SmolVLA。保存时自动备份并同步更新该目录中的两个字段。</p>
        <div class="mapping"><code>config.json</code> → <b>vlm_model_name</b></div>
        <div class="mapping"><code>policy_preprocessor.json</code> → <b>tokenizer_name</b></div>
        <label for="vision-path">配套模型路径</label>
        <input id="vision-path" class="input" v-model="draft" :disabled="disabled || saving"
          placeholder="选择建议路径或填写 models/ 下的目录" @input="notice = ''" />
        <div class="mapping">
          <button type="button" class="btn ghost" :disabled="disabled || saving" @click="draft = dependency; notice = ''">填入建议路径</button>
          <button type="button" class="btn" :disabled="disabled || saving || !selected.trim() || !draft.trim()" @click="save">{{ saving ? '保存中…' : '保存配套路径' }}</button>
        </div>
        <p v-if="notice" role="status">{{ notice }}</p>
      </template>
      <p v-else-if="policy === 'pi05'">PaliGemma 分词器默认缓存到 <code>models/hub/</code>，按 docs/MODELS.md 第 3.3 节下载。</p>
      <p v-else-if="policy === 'groot_n15'">Eagle 处理器默认放在 <code>models/lerobot/lerobot/eagle2hg-processor-groot-n1p5/</code>，需兼容 N1.5 的 LeRobot，见 docs/MODELS.md 第 3.3 节。</p>
    </template>
  </div>
</template>

<style scoped>
.guide { margin-top: 8px; padding: 12px; background: var(--bone); border-radius: var(--radius-sm); line-height: 1.6; display: grid; grid-template-columns: minmax(0, 1fr); gap: 6px; }
p { margin: 0; }
strong, code, b { color: var(--ink); }
code, .tree b { font-family: var(--font-mono); }
.path { user-select: all; }
.tree { padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--paper); }
.branch { margin-left: 5px; padding: 8px 0 0 16px; position: relative; }
.branch::before, .branch::after { content: ''; position: absolute; left: 0; }
.branch::before { top: 0; bottom: 0; border-left: 1px solid var(--line-strong); }
.branch:last-child::before { bottom: auto; height: 18px; }
.branch::after { top: 18px; width: 12px; border-top: 1px solid var(--line-strong); }
.folder, .mapping { display: flex; flex-wrap: wrap; align-items: baseline; gap: 3px 8px; }
.folder code { font-weight: 600; }
.folder span { color: var(--sage); }
.branch:first-of-type span { color: var(--clay); }
.files { margin: 4px 0 0 5px; padding-left: 10px; border-left: 1px solid var(--line); display: grid; }
.files code { color: var(--ink-soft); }
.step { padding-top: 8px; border-top: 1px solid var(--line); }
input { min-width: 0; width: 100%; }
.btn { min-height: 30px; font-size: inherit; padding: 5px 9px; }
</style>
