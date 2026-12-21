<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import AppIcon from './AppIcon.vue'
import { useTrainingCurve } from '../composables/useTrainingCurve'
import { statusLabels } from '../lib/format'

const { runs, run, id, loading, error, load, keys, selected, active, series } = useTrainingCurve()
const cursor = ref(0)
const plot = computed(() => {
  const { points } = series.value
  if (!points.length) return null
  const start = points[0].x
  const end = points[points.length - 1].x
  let low = points[0].y
  let high = low
  for (const { y } of points) {
    low = Math.min(low, y)
    high = Math.max(high, y)
  }
  const coords = points.map(({ x, y }) => ({
    x: start === end ? 50 : (x - start) / (end - start) * 100,
    y: low === high ? 50 : (high - y) / (high - low) * 100,
  }))
  const ticks = [high, high * 0.75 + low * 0.25, high / 2 + low / 2, low * 0.75 + high * 0.25, low]
    .map(n => Number(n.toPrecision(5)))
  return { start, end, low, high, ticks: new Set(ticks).size === 5 ? ticks : [high, low], coords, line: coords.map(p => p.x + ',' + p.y).join(' ') }
})
watch(series, ({ points }) => { cursor.value = Math.max(0, points.length - 1) })
const current = computed(() => series.value.points[cursor.value])
const marker = computed(() => plot.value?.coords[cursor.value])

function showNearest(event: PointerEvent) {
  if (!plot.value) return
  const bounds = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const target = (event.clientX - bounds.left) * 100 / bounds.width
  const { coords } = plot.value
  let lo = 0
  let hi = coords.length - 1
  while (lo < hi) {
    const mid = Math.floor((lo + hi) / 2)
    if (coords[mid].x < target) lo = mid + 1
    else hi = mid
  }
  cursor.value = lo && target - coords[lo - 1].x < coords[lo].x - target ? lo - 1 : lo
}
</script>

<template>
  <section v-panel-size class="panel training-curve" data-layout-id="training-curve" aria-label="训练结果">
    <header class="panel-head">
      <h2 class="panel-title">训练结果</h2>
      <button type="button" class="btn ghost" title="重新扫描模型目录和训练任务" :disabled="loading" @click="load(true)">
        <AppIcon name="refresh" />刷新训练结果
      </button>
    </header>
    <div class="panel-body">
      <div v-if="runs.length" class="selectors">
        <label class="field">
          <span class="field-label">训练任务</span>
          <select v-model="id" @change="load()">
            <option v-for="job in runs" :key="job.id" :value="job.id">
              {{ job.policy ? job.policy.toUpperCase() + ' · ' : '' }}{{ job.folder || job.job_id }} ·
              {{ job.status === 'folder' ? '模型目录' : statusLabels[job.status] || job.status }}
            </option>
          </select>
        </label>
        <label v-if="keys.length" class="field">
          <span class="field-label">训练指标</span>
          <select :value="active" @change="selected = ($event.target as HTMLSelectElement).value">
            <option v-for="key in keys" :key="key" :value="key">{{ key }}</option>
          </select>
        </label>
      </div>
      <p v-if="loading" role="status" class="panel-note">正在读取训练结果…</p>
      <p v-else-if="error" role="alert" class="panel-note">读取训练结果失败，请刷新重试。{{ error }}</p>
      <p v-else-if="!runs.length" class="panel-note">还没有训练任务或模型目录。训练结束后点击「刷新训练结果」重新扫描。</p>
      <p v-else-if="!plot && run?.folder" class="panel-note">
        已找到模型目录，但没有可绘制的指标。仅凭检查点无法还原训练曲线，请检查模型目录中的 metrics.jsonl。
      </p>
      <p v-else-if="!plot" class="panel-note">此任务暂无可绘制的数值指标。请确认作业生成了指标文件，或日志末段包含可识别的训练损失。</p>
      <template v-else-if="current && marker">
        <div class="readout">
          <span>{{ series.axis }} {{ current.x }}</span>
          <strong>{{ active }}　{{ current.y }}</strong>
          <span v-if="series.log">日志末段 · 数值精度以日志为准</span>
          <span v-else-if="run?.status === 'running'">运行中，仅展示近期记录</span>
        </div>
        <p v-if="plot.coords.length === 1" class="panel-note">目前只有一个数据点，记录更多指标后可绘制折线。</p>
        <div v-else class="chart">
          <div class="ticks">
            <template v-if="plot.high !== plot.low">
              <span v-for="tick in plot.ticks" :key="tick">{{ tick }}</span>
            </template>
            <span v-else class="constant">{{ plot.low }}</span>
          </div>
          <div class="graph" role="slider" tabindex="0" aria-label="查看训练数据点"
            :aria-valuemin="1" :aria-valuemax="plot.coords.length" :aria-valuenow="cursor + 1"
            :aria-valuetext="series.axis + current.x + '，' + active + ' ' + current.y"
            @pointermove="showNearest" @pointerdown="showNearest"
            @keydown.left.prevent="cursor = Math.max(0, cursor - 1)"
            @keydown.right.prevent="cursor = Math.min(plot.coords.length - 1, cursor + 1)"
            @keydown.home.prevent="cursor = 0" @keydown.end.prevent="cursor = plot.coords.length - 1">
            <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
              <path v-for="y in [0, 25, 50, 75, 100]" :key="y" :d="'M0 ' + y + 'h100'"
                stroke="var(--line)" stroke-dasharray="4 4" vector-effect="non-scaling-stroke" />
              <polygon v-if="plot.start !== plot.end" :points="'0,100 ' + plot.line + ' 100,100'"
                fill="var(--accent)" opacity=".07" />
              <polyline :points="plot.line" fill="none" stroke="var(--accent)" stroke-width="2"
                stroke-linejoin="round" vector-effect="non-scaling-stroke" />
            </svg>
            <span class="guide" :style="{ left: marker.x + '%' }" />
            <i :style="{ left: marker.x + '%', top: marker.y + '%' }" />
          </div>
          <div class="axis">
            <span v-if="plot.start !== plot.end">{{ plot.start }}</span>
            <span v-if="plot.start !== plot.end">{{ series.axis }}</span>
            <span>{{ plot.end }}</span>
          </div>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.training-curve { margin-bottom: 16px; container-type: inline-size; font-variant-numeric: tabular-nums; }
.selectors { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); gap: 16px; }
select { min-width: 0; }
.readout, .axis { display: flex; gap: 16px; align-items: center; flex-wrap: wrap; }
.readout { margin-top: 16px; color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
.readout strong { color: var(--accent); font: 600 15px var(--font-mono); }
.chart { display: grid; grid-template-columns: fit-content(28%) minmax(0, 1fr); gap: 8px 16px;
  margin: 24px 8px 0 0; font: 12px var(--font-mono); color: var(--muted); overflow-wrap: anywhere; }
.ticks { display: flex; flex-direction: column; justify-content: space-between; text-align: right; }
.constant, .axis span:only-child { margin: auto; }
.axis { grid-column: 2; justify-content: space-between; }
.graph { position: relative; height: 180px; cursor: crosshair; }
.graph svg { width: 100%; height: 100%; overflow: visible; }
.guide { position: absolute; inset-block: 0; border-left: 1px dashed var(--line-strong); pointer-events: none; }
.graph i { position: absolute; width: 12px; height: 12px; border-radius: 50%; transform: translate(-50%, -50%);
  background: var(--accent); border: 2px solid var(--paper); pointer-events: none; }
@container (max-width: 480px) { .selectors { grid-template-columns: minmax(0, 1fr); } }
</style>
