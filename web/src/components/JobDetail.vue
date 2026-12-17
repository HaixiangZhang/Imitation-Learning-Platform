<script setup lang="ts">
import { computed } from 'vue'

import type { GripperCommand } from '../api/types'
import type { JobDetailData, JobResultEnvelope } from '../api/types/job'
import { actionLabels, formatTime, formatValue } from '../lib/format'
import { useToast } from '../composables/useToast'
import AppIcon from './AppIcon.vue'
import LogPanel from './LogPanel.vue'
import MetricChart from './MetricChart.vue'
import StatusPill from './StatusPill.vue'

const props = defineProps<{
  detail: JobDetailData
  result?: JobResultEnvelope | null
  streamedLog?: string
  streaming?: boolean
}>()
defineEmits<{ stop: []; gripper: [command: GripperCommand] }>()

const toast = useToast()
const fullLog = computed(() => (props.detail.log || '') + (props.streamedLog || ''))
const running = computed(() => props.detail.job.status === 'running')
const recentMetrics = computed(() => props.detail.metrics.slice(-8))
const metricKeys = computed(() => (recentMetrics.value[0] ? Object.keys(recentMetrics.value[0]) : []))

const payload = computed(() => props.result?.result ?? null)
const resultError = computed(() => props.result?.error ?? '')
const summaryRows = computed(() => toRows(payload.value?.summary))
const summaryText = computed(() => {
  const value = payload.value?.summary
  return value && typeof value !== 'object' ? toText(value) : ''
})
const metricRows = computed(() => toRows(payload.value?.metrics))
const qualityRows = computed(() => toRows(payload.value?.quality))
const artifactItems = computed(() => toArtifacts(payload.value?.artifacts))

function toText(value: unknown): string {
  if (Array.isArray(value)) return value.map((item) => toText(item)).join('；')
  if (value && typeof value === 'object') return JSON.stringify(value)
  return formatValue(value)
}

function toRows(value: unknown): { key: string; text: string }[] {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return []
  return Object.entries(value as Record<string, unknown>).map(([key, item]) => ({
    key,
    text: toText(item),
  }))
}

interface ArtifactItem {
  label: string
  path: string
}

function toArtifact(value: unknown): ArtifactItem {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    const item = value as Record<string, unknown>
    return {
      label: typeof item.name === 'string' ? item.name : '',
      path: typeof item.path === 'string' ? item.path : toText(value),
    }
  }
  return { label: '', path: toText(value) }
}

function toArtifacts(value: unknown): ArtifactItem[] {
  if (!value) return []
  if (Array.isArray(value)) return value.map(toArtifact)
  if (typeof value === 'object') {
    return Object.entries(value as Record<string, unknown>).map(([key, item]) => ({
      label: key,
      path: toText(item),
    }))
  }
  return [{ label: '', path: toText(value) }]
}

async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    toast.push('ok', '路径已复制')
  } catch {
    toast.push('error', '无法写入剪贴板')
  }
}
</script>

<template>
  <section class="panel job-detail">
    <header class="panel-head">
      <div>
        <div class="detail-title">
          {{ actionLabels[detail.job.action] || detail.job.action }}
          <span class="mono muted">{{ detail.job.policy }}</span>
        </div>
        <div class="detail-meta">{{ detail.job.id }} · {{ formatTime(detail.job.created) }}</div>
      </div>
      <div class="detail-actions">
        <StatusPill :status="detail.job.status" />
        <button v-if="running" class="btn danger" type="button" @click="$emit('stop')">
          <AppIcon name="stop" class="icon" />
          停止进程
        </button>
      </div>
    </header>

    <div class="panel-body job-detail-body">
      <details>
        <summary>运行版本与数据指纹</summary>
        <dl class="result-rows">
          <div><dt>Git 提交</dt><dd>{{ detail.job.git_commit || '未记录' }}</dd></div>
          <div><dt>启动配置 SHA-256</dt><dd>{{ detail.job.config_hash || payload?.config?.hash || '未记录' }}</dd></div>
          <div><dt>输入数据指纹</dt><dd>{{ detail.job.dataset_fingerprint || '未记录' }}</dd></div>
          <div v-if="payload?.dataset?.fingerprint && payload.dataset.fingerprint !== detail.job.dataset_fingerprint">
            <dt>结果数据指纹</dt><dd>{{ payload.dataset.fingerprint }}</dd>
          </div>
        </dl>
      </details>
      <details>
        <summary>实际执行命令</summary>
        <pre class="code-block">{{ detail.job.command?.join(' ') || '未记录命令' }}</pre>
      </details>

      <div v-if="running && detail.job.action === 'record' && detail.job.gripper" class="gripper-bar">
        <div class="gripper-info">
          <span class="detail-section-title">夹爪控制</span>
          <span class="note">写入命令文件，驱动在下一帧读取，不会打断录制按键。</span>
        </div>
        <div class="gripper-actions">
          <button class="btn" type="button" @click="$emit('gripper', 'open')">张开</button>
          <button class="btn" type="button" @click="$emit('gripper', 'close')">闭合</button>
          <button class="btn ghost" type="button" @click="$emit('gripper', 'toggle')">切换</button>
        </div>
      </div>

      <section class="result-card">
        <header class="result-head">
          <h3 class="detail-section-title">任务结果</h3>
          <span v-if="payload" class="mono muted">
            {{ payload.action || detail.job.action }} · {{ payload.status || detail.job.status }}
            <template v-if="payload.schema_version"> · schema {{ payload.schema_version }}</template>
          </span>
        </header>

        <p v-if="result === undefined" class="note">正在读取 output/result.json…</p>
        <p v-else-if="resultError" class="note result-error">{{ resultError }}</p>
        <p v-else-if="!payload" class="note">
          该任务还没有 output/result.json；日志、指标和输出文件仍可在下方查看。
        </p>
        <template v-else>
          <div v-if="!summaryRows.length && !summaryText && !metricRows.length && !qualityRows.length && !artifactItems.length" class="note">
            result.json 已生成，但暂时没有 summary、metrics、quality 或 artifacts 内容。
          </div>

          <p v-if="summaryText" class="note">{{ summaryText }}</p>

          <div v-if="summaryRows.length" class="result-block">
            <span class="result-label">summary</span>
            <dl class="result-rows">
              <div v-for="row in summaryRows" :key="row.key">
                <dt>{{ row.key }}</dt>
                <dd>{{ row.text }}</dd>
              </div>
            </dl>
          </div>

          <div v-if="metricRows.length" class="result-block">
            <span class="result-label">metrics</span>
            <dl class="result-rows">
              <div v-for="row in metricRows" :key="row.key">
                <dt>{{ row.key }}</dt>
                <dd>{{ row.text }}</dd>
              </div>
            </dl>
          </div>

          <div v-if="qualityRows.length" class="result-block">
            <span class="result-label">quality</span>
            <dl class="result-rows">
              <div v-for="row in qualityRows" :key="row.key">
                <dt>{{ row.key }}</dt>
                <dd>{{ row.text }}</dd>
              </div>
            </dl>
          </div>

          <div v-if="artifactItems.length" class="result-block">
            <span class="result-label">artifacts</span>
            <div class="artifact-list">
              <div v-for="item in artifactItems" :key="item.label + item.path" class="artifact-row">
                <span class="artifact-path" :title="item.path">
                  <template v-if="item.label">{{ item.label }} · </template>{{ item.path }}
                </span>
                <button class="icon-btn" type="button" title="复制路径" @click="copy(item.path)">
                  <AppIcon name="copy" />
                </button>
              </div>
            </div>
          </div>
        </template>
      </section>

      <LogPanel
        :text="fullLog"
        :live="running"
        :label="'var/jobs/' + detail.job.id + '/console.log'"
      />

      <div class="detail-grid">
        <section>
          <h3 class="detail-section-title">训练指标</h3>
          <MetricChart :metrics="detail.metrics" />
          <table v-if="recentMetrics.length" class="metrics-table">
            <thead>
              <tr>
                <th v-for="key in metricKeys" :key="key">{{ key }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(metric, index) in recentMetrics" :key="index">
                <td v-for="key in metricKeys" :key="key">{{ metric[key] }}</td>
              </tr>
            </tbody>
          </table>
        </section>

        <section>
          <h3 class="detail-section-title">输出文件</h3>
          <div v-if="detail.artifacts.length" class="artifact-list">
            <div v-for="path in detail.artifacts" :key="path" class="artifact-row">
              <span class="artifact-path" :title="path">{{ path }}</span>
              <button class="icon-btn" type="button" title="复制路径" @click="copy(path)">
                <AppIcon name="copy" />
              </button>
            </div>
          </div>
          <p v-else class="note">任务还没有输出文件。</p>
        </section>
      </div>
    </div>
  </section>
</template>

<style scoped>
.job-detail-body {
  display: grid;
  gap: 16px;
}

.detail-title {
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 520;
  line-height: 1.2;
}

.detail-meta {
  margin-top: 3px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10.5px;
}

.detail-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.detail-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr);
  gap: 26px;
}

.detail-section-title {
  margin-bottom: 10px;
  color: var(--ink-soft);
  font-size: 12px;
  font-weight: 600;
}

.result-card {
  display: grid;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--bone);
}

.result-head {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: baseline;
  justify-content: space-between;
}

.result-head .detail-section-title {
  margin-bottom: 0;
}

.result-error {
  color: var(--danger);
}

.result-block {
  display: grid;
  gap: 4px;
}

.result-label {
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.result-rows {
  display: grid;
  gap: 3px;
  margin: 0;
}

.result-rows > div {
  display: grid;
  grid-template-columns: minmax(96px, 0.4fr) minmax(0, 1fr);
  gap: 10px;
  font-size: 11.5px;
}

.result-rows dt {
  color: var(--muted);
  font-family: var(--font-mono);
}

.result-rows dd {
  margin: 0;
  overflow-wrap: anywhere;
}

.artifact-list {
  max-height: 280px;
  overflow: auto;
}

.gripper-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--bone);
}

.gripper-info {
  display: grid;
  gap: 3px;
}

.gripper-info .detail-section-title {
  margin-bottom: 0;
}

.gripper-actions {
  display: flex;
  gap: 8px;
}

@media (max-width: 1180px) {
  .detail-grid {
    grid-template-columns: 1fr;
  }
}
</style>
