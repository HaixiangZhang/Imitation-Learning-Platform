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
let detailTimer: number | null = null
let listTimer: number | null = null

function stopStream() {
  closeStream?.()
  closeStream = null
  streaming.value = false
}

function isRunning() {
  return detail.value?.job.status === 'running'
}

async function loadJobs() {
  const params = new URLSearchParams({
    limit: String(PAGE_SIZE),
    offset: String(pageIndex.value * PAGE_SIZE),
  })
  if (filters.action) params.set('action', filters.action)
  if (filters.status) params.set('status', filters.status)
  if (filters.policy) params.set('policy', filters.policy)
  try {
    const data = await api.get<JobPage>(`/jobs?${params.toString()}`)
    if (!data.items.length && data.total > 0 && pageIndex.value > 0) {
      pageIndex.value = Math.max(0, Math.ceil(data.total / PAGE_SIZE) - 1)
      await loadJobs()
      return
    }
    page.value = data
    const visible = new Set(data.items.map((item) => item.id))
    checkedIds.value = checkedIds.value.filter((id) => visible.has(id))
  } catch (cause) {
    toast.push('error', errorMessage(cause))
  }
}

async function loadDetail(id = selectedId.value) {
  if (!id) {
    detail.value = null
    jobResult.value = undefined
    return
  }
  detailLoading.value = true
  try {
    const data = await api.get<JobDetailData>(`/detail?id=${encodeURIComponent(id)}`)
    // 直播中保留首次读到的日志尾部，避免与已经推送的增量内容重复渲染。
    const keepBaseLog = streaming.value && detail.value?.job.id === data.job.id
    const baseLog = detail.value?.log || ''
    if (data.job.status !== 'running') {
      stopStream()
      streamedLog.value = ''
    }
    detail.value = keepBaseLog ? { ...data, log: baseLog } : data
  } catch (cause) {
    detail.value = null
    toast.push('error', errorMessage(cause))
  } finally {
    detailLoading.value = false
  }
}

async function loadResult(id = selectedId.value) {
  if (!id) {
    jobResult.value = undefined
    return
  }
  try {
    jobResult.value = await api.get<JobResultEnvelope>(`/jobs/${encodeURIComponent(id)}/result`)
  } catch {
    jobResult.value = null
  }
}

function appendStreamed(chunk: string) {
  const next = streamedLog.value + chunk
  streamedLog.value = next.length > LOG_LIMIT ? next.slice(next.length - LOG_LIMIT) : next
}

function startStream() {
  stopStream()
  const current = detail.value
  if (!selectedId.value || !current) return
  // 从完整日志文件的字节数续读，避免用 60KB 尾部日志的长度当偏移。
  streaming.value = true
  closeStream = openJobStream(selectedId.value, current.log_size ?? 0, {
    onChunk: appendStreamed,
    onEnd: async () => {
      streaming.value = false
      streamedLog.value = ''
      await loadDetail()
      await loadResult()
      await loadJobs()
    },
    onError: async () => {
      streaming.value = false
      streamedLog.value = ''
      await loadDetail()
    },
  })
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
  await loadJobs()
  if (selectedId.value) {
    await loadDetail()
    await loadResult()
    if (isRunning() && !streaming.value) startStream()
  }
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

watch(
  selectedId,
  async (id) => {
    stopStream()
    streamedLog.value = ''
    detail.value = null
    jobResult.value = undefined
    if (!id) return
    await loadDetail(id)
    await loadResult(id)
    if (isRunning()) startStream()
  },
  { immediate: true },
)

watch(
  () => route.query.id,
  (value) => {
    const id = typeof value === 'string' ? value : ''
    if (id && id !== selectedId.value) selectedId.value = id
  },
)

onMounted(async () => {
  await loadJobs()
  listTimer = window.setInterval(() => loadJobs(), 5000)
  detailTimer = window.setInterval(async () => {
    if (!selectedId.value || !detail.value) return
    try {
      const data = await api.get<JobDetailData>(
        `/detail?id=${encodeURIComponent(selectedId.value)}`,
      )
      if (data.job.status !== 'running') {
        detail.value = data
        streamedLog.value = ''
        stopStream()
        await loadResult()
        await loadJobs()
      } else {
        detail.value = { ...data, log: detail.value.log }
      }
    } catch {
      // Keep the last known detail during a transient refresh failure.
    }
  }, 3000)
})

onUnmounted(() => {
  stopStream()
  if (detailTimer) window.clearInterval(detailTimer)
  if (listTimer) window.clearInterval(listTimer)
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
