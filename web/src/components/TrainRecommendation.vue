<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { recommendTraining } from '../api/models'
import type { TrainingInputs, TrainingRecommendation } from '../api/types/model'
import { errorMessage } from '../lib/format'
import type { FieldSpec } from '../lib/config'

const props = defineProps<{
  inputs: TrainingInputs
  fields: FieldSpec[]
  disabled: boolean
  resuming: boolean
}>()
const emit = defineEmits<{ apply: [values: TrainingRecommendation['values']] }>()
const suggestion = ref<TrainingRecommendation>()
const error = ref('')
const loading = ref(false)
const proposed = computed(() => props.fields.flatMap(field => {
  const value = suggestion.value?.values?.[field.key]
  return field.key.startsWith('train.') && value != null ? [{ ...field, value }] : []
}))

watch([() => props.inputs, () => props.resuming], ([inputs, resuming], _, onCleanup) => {
  suggestion.value = undefined
  error.value = ''
  loading.value = !resuming
  if (resuming) return
  let current = true
  const timer = window.setTimeout(async () => {
    try {
      const result = await recommendTraining(inputs)
      if (current) suggestion.value = result
    } catch (cause) {
      if (current) error.value = errorMessage(cause)
    } finally {
      if (current) loading.value = false
    }
  }, 350)
  onCleanup(() => { current = false; window.clearTimeout(timer) })
}, { immediate: true })

function apply() {
  if (props.disabled || !proposed.value.length) return
  emit('apply', Object.fromEntries(proposed.value.map(({ key, value }) => [key, value])))
}
</script>

<template>
  <section class="advice" aria-label="训练参数建议">
    <p v-if="resuming" class="note">恢复原生训练时使用检查点中的训练配置。清空恢复权重后可重新估算。</p>
    <p v-else-if="loading" class="note" role="status">正在根据硬件、底模和策略估算…</p>
    <p v-else-if="error" class="error-text" role="alert">估算失败。{{ error }}</p>
    <template v-else-if="suggestion">
      <p>{{ suggestion.summary }}</p>
      <dl v-if="proposed.length">
        <div v-for="item in proposed" :key="item.key">
          <dt>{{ item.label }}</dt><dd class="mono">{{ item.value }}</dd>
        </div>
      </dl>
      <p v-for="warning in suggestion.warnings" :key="warning" class="warning">{{ warning }}</p>
      <div class="advice-foot">
        <details v-if="suggestion.reasons?.length">
          <summary>估算依据</summary>
          <p v-for="reason in suggestion.reasons" :key="reason">{{ reason }}</p>
        </details>
        <button v-if="proposed.length" class="btn" type="button" :disabled="disabled" @click="apply">应用建议</button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.advice { display: grid; gap: 10px; font-size: 12px; line-height: 1.55; overflow-wrap: anywhere; }
.advice-foot { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.btn { min-height: 30px; padding: 5px 10px; font-size: 12px; }
.advice p, dl, dd { margin: 0; }
dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 92px), 1fr)); gap: 10px; padding: 10px 12px; border-radius: var(--radius-sm); background: var(--bone); }
dt, details { color: var(--muted); }
dd { font-size: 14px; font-weight: 550; }
summary { cursor: pointer; }
details[open] { flex-basis: 100%; }
.advice details p { margin-top: 5px; }
.warning { color: var(--danger); }
</style>
