<script setup lang="ts">
import { computed } from 'vue'

import type { JobSummary } from '../api/types'
import type { JobFilters } from '../api/types/job'
import { actionLabels, formatTime, statusLabels } from '../lib/format'
import StatusPill from './StatusPill.vue'

const props = defineProps<{
  jobs: JobSummary[]
  selectedId?: string
  total?: number
  page?: number
  pages?: number
  filters?: JobFilters
  policies?: string[]
  checked?: string[]
}>()

const emit = defineEmits<{
  select: [id: string]
  'update:filters': [filters: JobFilters]
  'update:page': [page: number]
  toggle: [id: string]
  'toggle-all': [checked: boolean]
}>()

const actions = Object.keys(actionLabels)
const statuses = Object.keys(statusLabels).filter((key) => key !== 'unknown')

const checkedIds = computed(() => props.checked ?? [])
const removable = computed(() => props.jobs.filter((job) => job.status !== 'running'))
const allChecked = computed(
  () => removable.value.length > 0 && removable.value.every((job) => checkedIds.value.includes(job.id)),
)

function changeFilter(key: keyof JobFilters, event: Event) {
  const value = (event.target as HTMLSelectElement).value
  const current = props.filters ?? { action: '', status: '', policy: '' }
  emit('update:filters', { ...current, [key]: value })
}

function goPage(next: number) {
  const max = Math.max(1, props.pages ?? 1)
  emit('update:page', Math.min(Math.max(1, next), max))
}
</script>

<template>
  <div v-if="filters" class="job-toolbar">
    <label class="check-all" title="全选当前页可删除的任务">
      <input
        type="checkbox"
        :checked="allChecked"
        :disabled="!removable.length"
        @change="emit('toggle-all', !allChecked)"
      />
      <span>全选</span>
    </label>
    <select :value="filters.action" aria-label="按任务类型筛选" @change="changeFilter('action', $event)">
      <option value="">全部类型</option>
      <option v-for="item in actions" :key="item" :value="item">{{ actionLabels[item] }}</option>
    </select>
    <select :value="filters.status" aria-label="按状态筛选" @change="changeFilter('status', $event)">
      <option value="">全部状态</option>
      <option v-for="item in statuses" :key="item" :value="item">{{ statusLabels[item] }}</option>
    </select>
    <select
      v-if="policies && policies.length"
      :value="filters.policy"
      aria-label="按策略筛选"
      @change="changeFilter('policy', $event)"
    >
      <option value="">全部策略</option>
      <option v-for="item in policies" :key="item" :value="item">{{ item }}</option>
    </select>
    <slot name="toolbar" />
    <span v-if="total !== undefined" class="mono muted job-total">共 {{ total }} 条</span>
  </div>

  <div v-if="jobs.length" class="job-list">
    <div v-for="job in jobs" :key="job.id" class="job-item">
      <input
        class="job-check"
        type="checkbox"
        :checked="checkedIds.includes(job.id)"
        :disabled="job.status === 'running'"
        :title="job.status === 'running' ? '运行中的任务不能删除' : `选择 ${job.id}`"
        @change="emit('toggle', job.id)"
      />
      <button
        class="job-row"
        :class="{ active: job.id === selectedId }"
        type="button"
        @click="$emit('select', job.id)"
      >
        <span class="job-main">
          <span class="job-title">
            {{ actionLabels[job.action] || job.action }}
            <span v-if="job.action !== 'record'" class="mono muted">{{ job.policy }}</span>
          </span>
          <span class="job-meta">{{ job.id }} · {{ formatTime(job.created) }}</span>
        </span>
        <StatusPill :status="job.status" />
      </button>
    </div>
  </div>
  <div v-else class="empty">
    <strong>{{ filters ? '没有匹配的运行记录' : '还没有运行记录' }}</strong>
    <span v-if="filters">调整筛选条件，或到数据采集、模型训练页发起新任务。</span>
    <span v-else>从数据采集或模型训练开始，任务会出现在这里。</span>
  </div>

  <div v-if="pages && pages > 1" class="job-pager">
    <button class="btn ghost" type="button" :disabled="(page ?? 1) <= 1" @click="goPage((page ?? 1) - 1)">
      上一页
    </button>
    <span class="mono muted">{{ page ?? 1 }} / {{ pages }}</span>
    <button class="btn ghost" type="button" :disabled="(page ?? 1) >= pages" @click="goPage((page ?? 1) + 1)">
      下一页
    </button>
  </div>
</template>

<style scoped>
.job-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  margin-bottom: 10px;
}

.check-all {
  display: inline-flex;
  gap: 5px;
  align-items: center;
  padding: 5px 8px;
  border: 1px solid var(--line-strong);
  border-radius: 7px;
  color: var(--ink-soft);
  font-size: 11.5px;
  cursor: pointer;
}

.check-all input,
.job-check {
  width: 14px;
  height: 14px;
  margin: 0;
  accent-color: var(--clay);
}

.job-item {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 10px;
  align-items: center;
  padding-left: 14px;
  border-bottom: 1px solid var(--line);
}

.job-item:last-child {
  border-bottom: 0;
}

.job-item .job-row { border-bottom: 0; }

.job-title {
  min-width: 0;
  flex-wrap: wrap;
  overflow-wrap: anywhere;
}

.job-toolbar select {
  min-width: 96px;
  padding: 5px 22px 5px 8px;
  border: 1px solid var(--line-strong);
  border-radius: 7px;
  background-color: var(--paper);
  color: var(--ink);
  font-size: 11.5px;
}

.job-total {
  margin-left: auto;
  font-size: 11px;
}

.job-pager {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  margin-top: 10px;
  font-size: 11.5px;
}
</style>
