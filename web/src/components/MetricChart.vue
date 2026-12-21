<script setup lang="ts">
import { computed, ref } from 'vue'

import type { MetricPoint } from '../api/types'

const props = defineProps<{ metrics: MetricPoint[] }>()

const WIDTH = 600
const HEIGHT = 132
const PAD = 12
const PREFERRED = ['val_mse', 'loss', 'success_rate', 'latency_ms']

const selected = ref('')

const numericKeys = computed(() => {
  const keys = new Set<string>()
  for (const metric of props.metrics) {
    for (const [key, value] of Object.entries(metric)) {
      if (typeof value === 'number' && Number.isFinite(value)) keys.add(key)
    }
  }
  return [...keys]
})

const activeKey = computed(() => {
  if (selected.value && numericKeys.value.includes(selected.value)) return selected.value
  for (const key of PREFERRED) {
    if (numericKeys.value.includes(key)) return key
  }
  return numericKeys.value[0] || ''
})

const values = computed(() =>
  props.metrics
    .map((metric) => metric[activeKey.value])
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value)),
)

const points = computed(() => {
  const data = values.value
  if (data.length < 2) return ''
  const min = Math.min(...data)
  const max = Math.max(...data)
  const span = max - min || 1
  return data
    .map((value, index) => {
      const x = PAD + (index * (WIDTH - PAD * 2)) / (data.length - 1)
      const y = HEIGHT - PAD - ((value - min) / span) * (HEIGHT - PAD * 2)
      return `${x},${y}`
    })
    .join(' ')
})

const latest = computed(() =>
  values.value.length ? values.value[values.value.length - 1].toFixed(5) : '—',
)

function selectMetric(event: Event) {
  selected.value = (event.target as HTMLSelectElement).value
}
</script>

<template>
  <div class="metric-chart">
    <div v-if="numericKeys.length" class="metric-toolbar">
      <label>
        <span>指标</span>
        <select :value="activeKey" @change="selectMetric">
          <option v-for="key in numericKeys" :key="key" :value="key">{{ key }}</option>
        </select>
      </label>
      <span class="metric-meta"><b>{{ latest }}</b></span>
    </div>
    <svg
      v-if="points"
      viewBox="0 0 600 132"
      preserveAspectRatio="none"
      role="img"
      :aria-label="activeKey + ' 曲线'"
    >
      <line class="axis" x1="12" y1="120" x2="588" y2="120" />
      <polyline class="line" :points="points" />
    </svg>
    <p v-else-if="numericKeys.length" class="note">
      指标 {{ activeKey }} 只有一个数据点，再多记录几次即可绘制曲线。
    </p>
    <p v-else class="note">
      还没有可绘制的数值指标。任务写入 metrics.jsonl 后，图例会列出所有数值型指标。
    </p>
  </div>
</template>

<style scoped>
.metric-toolbar {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.metric-toolbar label {
  display: flex;
  gap: 8px;
  align-items: center;
  color: var(--muted);
  font-size: 11.5px;
}

.metric-toolbar select {
  min-width: 120px;
  padding: 5px 24px 5px 8px;
  border: 1px solid var(--line-strong);
  border-radius: 7px;
  background-color: var(--paper);
  color: var(--ink);
  font-family: var(--font-mono);
  font-size: 11.5px;
}
</style>
