<script setup lang="ts">
import { computed } from 'vue'

import type { DatasetQuality } from '../api/types/quality'
import { formatTime, formatValue } from '../lib/format'

const props = defineProps<{
  data: DatasetQuality | null
  busy?: boolean
  message?: string
}>()

const emit = defineEmits<{ refresh: [] }>()

const report = computed(() => props.data?.quality ?? null)
const manifest = computed(() => props.data?.manifest ?? null)

const status = computed<{ label: string; kind: string }>(() => {
  if (!props.data?.exists) return { label: '不可用', kind: 'shared' }
  if (!report.value) return { label: '缺少报告', kind: 'shared' }
  return report.value.ok ? { label: '通过', kind: 'pass' } : { label: '未通过', kind: 'fail' }
})

const episodeCount = computed(
  () => report.value?.episodes?.count ?? manifest.value?.dataset?.episodes ?? null,
)
const badCount = computed(() => report.value?.episodes?.bad?.length ?? 0)
const fps = computed(() => {
  const value = report.value?.fps
  return value ? `${formatValue(value.dataset)} / ${formatValue(value.record)}` : '—'
})

const fingerprint = computed(
  () => report.value?.fingerprint || manifest.value?.dataset?.fingerprint || '',
)

const errors = computed(() => report.value?.errors ?? [])
const warnings = computed(() => {
  const items = [...(props.data?.warnings ?? []), ...(report.value?.warnings ?? [])]
  return [...new Set(items)]
})

const episodeRows = computed(() => {
  const episodes = report.value?.episodes
  const lengths = episodes?.lengths ?? {}
  const bad = new Set(episodes?.bad ?? [])
  return Object.keys(lengths)
    .map((key) => ({ index: Number(key), length: lengths[key], bad: bad.has(Number(key)) }))
    .sort((a, b) => a.index - b.index)
})

const splitRows = computed(() => {
  const split = props.data?.split
  if (!split) return []
  return [
    { label: 'train', value: split.train?.length ?? 0 },
    { label: 'val', value: split.val?.length ?? 0 },
    { label: 'test', value: split.test?.length ?? 0 },
  ]
})

const record = computed(() => manifest.value?.record ?? null)
</script>

<template>
  <section v-panel-size data-layout-id="quality" class="panel">
    <header class="panel-head">
      <span class="panel-title">质量报告</span>
      <div class="quality-actions">
        <span class="tag" :data-kind="status.kind">{{ status.label }}</span>
        <button
          class="btn ghost quality-refresh"
          type="button"
          :disabled="busy"
          @click="emit('refresh')"
        >
          {{ busy ? '读取中…' : '刷新' }}
        </button>
      </div>
    </header>
    <div class="panel-body">
      <p v-if="message" class="error-text">{{ message }}</p>
      <p v-else-if="!data" class="note">
        {{ busy ? '正在读取质量报告…' : '选择数据集后会自动读取质量报告。' }}
      </p>
      <p v-else-if="!data.exists" class="error-text">{{ data.message || '数据集不可用' }}</p>

      <template v-else-if="!report">
        <p class="note">
          还没有质量报告。先点击上方「检查数据集」运行一次 inspect，会生成
          <span class="inline-code">quality.json</span>、<span class="inline-code">manifest.json</span>
          和 <span class="inline-code">split.json</span>。
        </p>
        <ul v-if="warnings.length" class="quality-list">
          <li v-for="(item, index) in warnings" :key="index">{{ item }}</li>
        </ul>
      </template>

      <template v-else>
        <div class="quality-stats">
          <div>
            <span>episodes</span>
            <b class="mono">{{ formatValue(episodeCount) }}</b>
          </div>
          <div>
            <span>坏 episode</span>
            <b class="mono" :class="{ 'quality-bad': badCount }">{{ badCount }}</b>
          </div>
          <div>
            <span>fps（数据 / 采集）</span>
            <b class="mono">{{ fps }}</b>
          </div>
          <div>
            <span>最短帧数要求</span>
            <b class="mono">{{ formatValue(report.episodes?.min_frames) }}</b>
          </div>
        </div>

        <div class="quality-block">
          <span class="quality-label">fingerprint</span>
          <p class="quality-fingerprint mono">{{ fingerprint || '—' }}</p>
        </div>

        <div v-if="report.checked_at" class="quality-block">
          <span class="quality-label">检查时间</span>
          <p class="mono">{{ formatTime(report.checked_at) }}</p>
        </div>

        <div v-if="errors.length" class="quality-block">
          <span class="quality-label">errors（{{ errors.length }}）</span>
          <ul class="quality-list" data-tone="error">
            <li v-for="(item, index) in errors" :key="index">{{ item }}</li>
          </ul>
        </div>
        <p v-else class="note quality-pass">errors：无</p>

        <div class="quality-block">
          <span class="quality-label">warnings（{{ warnings.length }}）</span>
          <ul v-if="warnings.length" class="quality-list">
            <li v-for="(item, index) in warnings" :key="index">{{ item }}</li>
          </ul>
          <p v-else class="note">warnings：无</p>
        </div>

        <div v-if="episodeRows.length" class="quality-block">
          <span class="quality-label">episode 明细（{{ episodeRows.length }}）</span>
          <div class="episode-table">
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>帧数</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in episodeRows" :key="row.index">
                  <td class="mono">{{ row.index }}</td>
                  <td class="mono">{{ row.length }}</td>
                  <td>
                    <span class="episode-status" :data-bad="row.bad ? 'bad' : 'ok'">
                      {{ row.bad ? '偏短' : '正常' }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div v-if="splitRows.length" class="quality-block">
          <span class="quality-label">数据划分 · 按实际轨迹数</span>
          <div v-if="splitRows.some(item => item.value)" class="split-bar" aria-hidden="true">
            <span v-for="item in splitRows" :key="item.label" :style="{ flexGrow: item.value }" />
          </div>
          <div class="quality-meta">
            <span v-for="item in splitRows" :key="item.label">
              {{ item.label }} <b class="mono">{{ item.value }}</b>
            </span>
          </div>
        </div>

        <div v-if="record" class="quality-block">
          <span class="quality-label">采集信息</span>
          <div class="quality-meta">
            <span>操作者 {{ record.operator || '—' }}</span>
            <span>场景 {{ record.scene || '—' }}</span>
            <span>任务 {{ manifest?.task?.instruction || '—' }}</span>
          </div>
        </div>

        <p v-if="data.source" class="quality-source mono">{{ data.source }}</p>
      </template>
    </div>
  </section>
</template>

<style scoped>
.split-bar { display: flex; height: 6px; overflow: hidden; border-radius: 4px; background: var(--bone); }
.split-bar span { background: var(--accent); }
.split-bar span:nth-child(2) { opacity: .55; }
.split-bar span:last-child { opacity: .22; }

.quality-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.quality-refresh {
  min-height: 28px;
  padding: 5px 9px;
  font-size: 11.5px;
}

.tag[data-kind='pass'] {
  background: var(--sage-soft);
  color: var(--sage);
}

.tag[data-kind='fail'] {
  background: var(--danger-soft);
  color: var(--danger);
}

.quality-stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);
}

.quality-stats > div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
}

.quality-stats span {
  color: var(--muted);
}

.quality-stats b {
  font-weight: 540;
}

.quality-bad {
  color: var(--danger);
}

.quality-block {
  margin-top: 14px;
}

.quality-label {
  display: block;
  margin-bottom: 6px;
  color: var(--muted);
  font-size: 11px;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.quality-fingerprint {
  color: var(--ink-soft);
  overflow-wrap: anywhere;
}

.quality-list {
  display: grid;
  gap: 4px;
  margin: 0;
  padding-left: 16px;
  color: var(--ink-soft);
  font-size: 11.5px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.quality-list[data-tone='error'] {
  color: var(--danger);
}

.quality-pass {
  margin-top: 12px;
}

.episode-table {
  max-height: 260px;
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}

.episode-table table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
}

.episode-table th {
  position: sticky;
  top: 0;
  padding: 6px 10px;
  border-bottom: 1px solid var(--line);
  background: var(--bone);
  color: var(--muted);
  font-weight: 540;
  text-align: left;
}

.episode-table td {
  padding: 5px 10px;
  border-bottom: 1px solid var(--line);
  color: var(--ink-soft);
}

.episode-table tr:last-child td {
  border-bottom: 0;
}

.episode-status[data-bad='bad'] {
  color: var(--danger);
}

.quality-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  color: var(--ink-soft);
  font-size: 12px;
}

.quality-source {
  margin-top: 14px;
  padding-top: 10px;
  border-top: 1px solid var(--line);
  color: var(--muted);
  overflow-wrap: anywhere;
}
</style>
