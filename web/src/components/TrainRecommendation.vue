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

const modes = { cpu: 'CPU', single: '单卡', parallel: '数据并行', sharded: '模型分片', unavailable: '暂无可用方案' }
const count = computed(() => Number(suggestion.value?.values?.['train.gpu_count']))
const batch = computed(() => Number(suggestion.value?.values?.['train.batch_size']))
const canApply = computed(() => {
  const plan = suggestion.value
  if (!plan || !proposed.value.length || props.resuming || plan.mode === 'unavailable') return false
  if (props.inputs.sharding && plan.mode !== 'sharded') return false
  if (plan.mode === 'sharded') {
    return props.inputs.policy === 'smolvla' && props.inputs.allow_sharding !== false &&
      plan.values['train.model_sharding'] === true && plan.values['train.device'] === 'cuda' &&
      count.value === 2 && Number.isSafeInteger(batch.value) && batch.value > 0
  }
  if (plan.mode === 'parallel') {
    return plan.values['train.device'] === 'cuda' && Number.isSafeInteger(count.value) && count.value > 1 &&
      Number.isSafeInteger(batch.value) && batch.value > 0 && batch.value % count.value === 0
  }
  return true
})

watch([() => props.inputs, () => props.resuming], ([inputs, resuming], _, onCleanup) => {
  suggestion.value = undefined
  error.value = ''
  loading.value = !resuming
  if (resuming) return
  let current = true
  const timer = window.setTimeout(async () => {
    try {
      const result = await recommendTraining(inputs)
      if (!current) return
      if (inputs.sharding && result.mode !== 'sharded' && result.mode !== 'unavailable') {
        suggestion.value = { mode: 'unavailable', summary: '未获得分片估算，请检查服务版本和双卡配置。', values: {}, reasons: [], warnings: [] }
      } else {
        suggestion.value = result
      }
    } catch (cause) {
      if (current) error.value = errorMessage(cause)
    } finally {
      if (current) loading.value = false
    }
  }, 350)
  onCleanup(() => { current = false; window.clearTimeout(timer) })
}, { immediate: true })

function apply() {
  const plan = suggestion.value
  if (props.disabled || !canApply.value || !plan) return
  const changes = Object.fromEntries(proposed.value.map(({ key, value }) => [key, value]))
  if (plan.mode) {
    changes['train.gpu_count'] = plan.mode === 'parallel' || plan.mode === 'sharded' ? count.value : 1
    if (props.inputs.policy === 'smolvla') changes['train.model_sharding'] = plan.mode === 'sharded'
  }
  emit('apply', changes)
}

defineExpose({ apply, hasSuggestions: canApply })
</script>

<template>
  <section class="advice" aria-label="训练参数建议">
    <p v-if="resuming" class="note">续训期间暂停参数建议。恢复原生训练时使用检查点中的训练配置。清空恢复权重后可重新估算。</p>
    <p v-else-if="loading" class="note" role="status">正在根据硬件、底模和策略估算…</p>
    <p v-else-if="error" class="error-text" role="alert">估算失败。{{ error }}</p>
    <template v-else-if="suggestion">
      <p>{{ suggestion.summary }}</p>
      <p v-if="suggestion.mode && suggestion.mode !== 'unavailable'" class="strategy">
        <strong>{{ modes[suggestion.mode] }}</strong>
        <template v-if="count && suggestion.values['train.device'] === 'cuda'"> · {{ count }} 张 GPU</template>
        <template v-if="batch"> · 全局批量 {{ batch }}</template>
        <template v-if="suggestion.mode === 'parallel' && canApply"> · 每卡 {{ batch / count }} 个样本</template>
        <template v-if="suggestion.mode === 'sharded'"> · 同一样本依次经过两张卡</template>
      </p>
      <div v-if="suggestion.gpus?.length" class="devices">
        <p class="note">显存 · 空闲 / 总量（MiB）</p>
        <div v-for="gpu in suggestion.gpus" :key="gpu.index" class="gpu">
          <span>GPU {{ gpu.index }} · {{ gpu.name }}</span>
          <span class="mono">{{ gpu.free_mib }} / {{ gpu.total_mib }}</span>
          <strong v-if="suggestion.selected_gpus?.includes(gpu.index)">建议使用</strong>
        </div>
      </div>
      <dl v-if="proposed.length">
        <div v-for="item in proposed" :key="item.key">
          <dt>{{ item.label }}</dt><dd class="mono">{{ item.value }}</dd>
        </div>
      </dl>
      <p v-for="warning in suggestion.warnings" :key="warning" class="warning">{{ warning }}</p>
      <details v-if="suggestion.reasons?.length">
        <summary>估算依据</summary>
        <p v-for="reason in suggestion.reasons" :key="reason">{{ reason }}</p>
      </details>
    </template>
  </section>
</template>

<style scoped>
.advice { display: grid; gap: 10px; font-size: 12px; line-height: 1.55; overflow-wrap: anywhere; }
.advice p, dl, dd { margin: 0; }
.strategy strong, .gpu strong { color: var(--clay); }
.devices { display: grid; gap: 4px; min-width: 0; }
.gpu { display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 10px; }
.gpu span:first-child { flex: 1 1 120px; }
dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 92px), 1fr)); gap: 10px; padding: 10px 12px; border-radius: var(--radius-sm); background: var(--bone); }
dt, details { color: var(--muted); }
dd { font-size: 14px; font-weight: 550; }
summary { cursor: pointer; }
.advice details p { margin-top: 5px; }
.warning { color: var(--danger); }
</style>
