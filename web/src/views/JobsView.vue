<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { api } from '../api/client'
import { deleteJobs } from '../api/jobs'
import type { GripperCommand } from '../api/types'
import type { JobDetailData, JobFilters, JobPage, JobResultEnvelope } from '../api/types/job'
import { openJobStream } from '../api/stream'
import AppIcon from '../components/AppIcon.vue'
import JobDetail from '../components/JobDetail.vue'
import JobList from '../components/JobList.vue'
import PageHeader from '../components/PageHeader.vue'
import { useToast } from '../composables/useToast'
import { errorMessage } from '../lib/format'
import { useStudio } from '../stores/studio'

const PAGE_SIZE = 20
const LOG_LIMIT = 200_000

const studio = useStudio()
const route = useRoute()
const router = useRouter()
const toast = useToast()

const selectedId = ref(typeof route.query.id === 'string' ? route.query.id : '')
const detail = ref<JobDetailData | null>(null)
const jobResult = ref<JobResultEnvelope | null | undefined>(undefined)
const streamedLog = ref('')
const streaming = ref(false)
const detailLoading = ref(false)

const filters = reactive<JobFilters>({ action: '', status: '', policy: '' })
const pageIndex = ref(0)
const page = ref<JobPage>({ items: [], total: 0, limit: PAGE_SIZE, offset: 0 })
const jobs = computed(() => page.value.items)
const pageCount = computed(() => Math.max(1, Math.ceil(page.value.total / PAGE_SIZE)))
const pageNumber = computed(() => pageIndex.value + 1)

const checkedIds = ref<string[]>([])
const deleting = ref(false)
const confirmingDelete = ref(false)

let closeStream: (() => void) | null = null
let listVersion = 0
let detailVersion = 0
let listPending = false
let active = false
let listTimer: number | null = null

function stopStream() {
  closeStream?.()
  closeStream = null
  streaming.value = false
}

async function loadJobs() {
  if (!active) return
  const version = ++listVersion
  listPending = true
  const params = new URLSearchParams({
    limit: String(PAGE_SIZE),
    offset: String(pageIndex.value * PAGE_SIZE),
  })
  if (filters.action) params.set('action', filters.action)
  if (filters.status) params.set('status', filters.status)
  if (filters.policy) params.set('policy', filters.policy)
  try {
    const data = await api.get<JobPage>(`/jobs?${params.toString()}`, { silent: true })
    if (version !== listVersion) return
    if (!data.items.length && data.total > 0 && pageIndex.value > 0) {
      pageIndex.value = Math.max(0, Math.ceil(data.total / PAGE_SIZE) - 1)
      await loadJobs()
      return
    }
    page.value = data
    const visible = new Set(data.items.map((item) => item.id))
    checkedIds.value = checkedIds.value.filter((id) => visible.has(id))
  } catch (cause) {
    if (version === listVersion) toast.push('error', errorMessage(cause))
  } finally {
    if (version === listVersion) listPending = false
  }
}

async function loadDetail() {
  const id = selectedId.value
  if (!active || !id) return
  const version = ++detailVersion
  const current = () => version === detailVersion && selectedId.value === id
  stopStream()
  detailLoading.value = true
  try {
    const data = await api.get<JobDetailData>(`/detail?id=${encodeURIComponent(id)}`, { silent: true })
    if (!current()) return
    detail.value = data
    streamedLog.value = ''
    if (data.job.status === 'running') {
      streaming.value = true
      // 完整文件的字节偏移与详情中截取的日志尾部长度不同。
      closeStream = openJobStream(id, data.log_size, {
        onChunk(chunk) {
          if (current()) streamedLog.value = (streamedLog.value + chunk).slice(-LOG_LIMIT)
        },
        onMetrics(points) {
          if (current() && detail.value) detail.value.metrics = points
        },
        onEnd() {
          if (current()) void refresh()
        },
        onError() {
          // 下一次列表刷新时取新快照并续读，避免服务离线时快速重连。
          if (current()) stopStream()
        },
      })
      return
    }
    try {
      const result = await api.get<JobResultEnvelope>(`/jobs/${encodeURIComponent(id)}/result`, { silent: true })
      if (current()) jobResult.value = result
    } catch {
      if (current()) jobResult.value = null
    }
  } catch (cause) {
    if (current()) toast.push('error', errorMessage(cause))
  } finally {
    if (current()) detailLoading.value = false
  }
}

async function selectJob(id: string) {
  if (selectedId.value === id) return
  selectedId.value = id
  await router.replace({ path: '/jobs', query: { id } })
}

async function stopJob() {
  if (!selectedId.value) return
  try {
    await studio.stop(selectedId.value)
    toast.push('info', '已发送停止信号')
    await loadDetail()
    await loadJobs()
  } catch (cause) {
    toast.push('error', errorMessage(cause))
  }
}

async function refresh() {
  await Promise.all([loadJobs(), loadDetail()])
}

async function applyFilters(next: JobFilters) {
  Object.assign(filters, next)
  pageIndex.value = 0
  await loadJobs()
}

async function goPage(next: number) {
  if (next === pageNumber.value) return
  pageIndex.value = next - 1
  await loadJobs()
}

function toggleChecked(id: string) {
  checkedIds.value = checkedIds.value.includes(id)
    ? checkedIds.value.filter((item) => item !== id)
    : [...checkedIds.value, id]
}

function toggleAll(checked: boolean) {
  const ids = jobs.value.filter((job) => job.status !== 'running').map((job) => job.id)
  checkedIds.value = checked
    ? ids
    : checkedIds.value.filter((id) => !ids.includes(id))
}

async function confirmDelete() {
  if (!checkedIds.value.length || deleting.value) return
  deleting.value = true
  try {
    const result = await deleteJobs(checkedIds.value)
    const deleted = result.deleted ?? []
    const skippedRunning = (result.skipped ?? []).some((item) => item.reason === 'running')
    if (deleted.length) toast.push('ok', `已删除 ${deleted.length} 条运行记录`)
    if (skippedRunning) toast.push('info', '运行中的任务已跳过')
    confirmingDelete.value = false
    checkedIds.value = checkedIds.value.filter((id) => !deleted.includes(id))
    if (deleted.includes(selectedId.value)) {
      selectedId.value = ''
      await router.replace({ path: '/jobs' })
    }
    await loadJobs()
  } catch (cause) {
    toast.push('error', errorMessage(cause))
  } finally {
    deleting.value = false
  }
}

const gripperLabels: Record<GripperCommand, string> = {
  open: '张开',
  close: '闭合',
  toggle: '切换',
}

async function setGripper(command: GripperCommand) {
  if (!selectedId.value) return
  try {
    await studio.setGripper(selectedId.value, command)
    toast.push('ok', `夹爪命令已发送：${gripperLabels[command]}`)
  } catch (cause) {
    toast.push('error', errorMessage(cause))
  }
}

watch(selectedId, () => {
  ++detailVersion
  stopStream()
  streamedLog.value = ''
  detail.value = null
  detailLoading.value = false
  jobResult.value = undefined
  void loadDetail()
})

watch(
  () => route.query.id,
  (value) => {
    selectedId.value = typeof value === 'string' ? value : ''
  },
)

function pause() {
  active = false
  ++listVersion
  ++detailVersion
  listPending = false
  detailLoading.value = false
  stopStream()
  if (listTimer !== null) window.clearInterval(listTimer)
  listTimer = null
}

function updateVisibility() {
  if (document.hidden) return pause()
  if (active) return
  active = true
  void refresh()
  listTimer = window.setInterval(() => {
    if (!listPending) void loadJobs()
    if (!streaming.value && !detailLoading.value && detail.value?.job.status === 'running') {
      void loadDetail()
    }
  }, 5000)
}

onMounted(() => {
  document.addEventListener('visibilitychange', updateVisibility)
  updateVisibility()
})

onUnmounted(() => {
  document.removeEventListener('visibilitychange', updateVisibility)
  pause()
})
</script>

<template>
  <PageHeader
    title="运行记录"
    description="查看真实进程状态、控制台输出、训练指标和产物路径。"
  >
    <template #actions>
      <button class="btn ghost" type="button" @click="refresh">
        <AppIcon name="refresh" class="icon" />
        刷新
      </button>
    </template>
  </PageHeader>

  <div class="jobs-layout">
    <section class="panel jobs-side">
      <header class="panel-head">
        <span class="panel-title">任务</span>
        <span class="mono muted">{{ page.total }}</span>
      </header>
      <div class="panel-body tight">
        <JobList
          :jobs="jobs"
          :selected-id="selectedId"
          :total="page.total"
          :page="pageNumber"
          :pages="pageCount"
          :filters="filters"
          :policies="studio.policies"
          :checked="checkedIds"
          @select="selectJob"
          @update:filters="applyFilters"
          @update:page="goPage"
          @toggle="toggleChecked"
          @toggle-all="toggleAll"
        >
          <template #toolbar>
            <button
              class="btn danger delete-btn"
              type="button"
              :disabled="!checkedIds.length || deleting"
              @click="confirmingDelete = true"
            >
              {{ deleting ? '正在删除…' : `删除选中（${checkedIds.length}）` }}
            </button>
            <div v-if="confirmingDelete && checkedIds.length" class="delete-confirm">
              <span>
                会删除 <code>var/jobs/&lt;id&gt;</code> 目录且不可恢复，确认删除
                {{ checkedIds.length }} 条运行记录？
              </span>
              <button class="btn danger" type="button" :disabled="deleting" @click="confirmDelete">
                确认删除
              </button>
              <button
                class="btn ghost"
                type="button"
                :disabled="deleting"
                @click="confirmingDelete = false"
              >
                取消
              </button>
            </div>
          </template>
        </JobList>
      </div>
    </section>

    <section v-if="detail" class="jobs-main">
      <JobDetail
        :detail="detail"
        :result="jobResult"
        :streamed-log="streamedLog"
        :streaming="streaming"
        @stop="stopJob"
        @gripper="setGripper"
      />
    </section>

    <section v-else class="panel jobs-empty">
      <div class="empty">
        <strong>{{ detailLoading ? '正在读取任务…' : '选择一个任务' }}</strong>
        <span>左侧列表中的运行记录会在这里展开日志、指标和输出文件。</span>
      </div>
    </section>
  </div>
</template>

<style scoped>
.delete-btn {
  min-height: 28px;
  padding: 5px 9px;
  font-size: 11.5px;
}

.delete-confirm {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  width: 100%;
  padding: 8px 10px;
  border: 1px solid #d9b9b0;
  border-radius: 7px;
  background: var(--danger-soft);
  color: var(--danger);
  font-size: 11.5px;
  line-height: 1.5;
}

.delete-confirm code {
  font-family: var(--font-mono);
}

.delete-confirm .btn {
  min-height: 26px;
  padding: 4px 9px;
  font-size: 11.5px;
}

.jobs-layout {
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}

.jobs-side {
  position: sticky;
  top: 88px;
  display: flex;
  flex-direction: column;
  max-height: calc(100vh - 112px);
}

.jobs-side .panel-body {
  overflow: auto;
}

.jobs-main {
  min-width: 0;
}

.jobs-empty {
  display: grid;
  min-height: 420px;
  place-items: center;
}

@media (max-width: 820px) {
  .jobs-layout {
    grid-template-columns: 1fr;
  }

  .jobs-side {
    position: static;
    max-height: none;
  }
}
</style>
