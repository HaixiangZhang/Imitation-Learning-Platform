<script setup lang="ts">
import { nextTick, onMounted, onUnmounted, ref } from 'vue'

import { api } from '../api/client'
import type { GripperCommand, JobDetail, JobSummary } from '../api/types'
import { errorMessage } from '../lib/format'
import { useStudio } from '../stores/studio'
import LogPanel from './LogPanel.vue'
import RecordKeys from './RecordKeys.vue'
import StatusPill from './StatusPill.vue'

const props = defineProps<{ job: JobSummary }>()
const emit = defineEmits<{ end: [job: JobSummary]; cameras: [names: string[]]; closing: [] }>()
const studio = useStudio()
const terminal = ref<HTMLElement>()
const log = ref('')
const closing = ref(false)
const error = ref('')
let timer: number | undefined
let disposed = false

function closeControls() {
  closing.value = true
  emit('closing')
}

async function refresh() {
  try {
    const detail = await api.get<JobDetail>(`/detail?id=${encodeURIComponent(props.job.id)}`, { silent: true, timeoutMs: 4000 })
    if (disposed) return
    log.value = detail.log
    error.value = ''
    if (detail.job.status !== 'running') {
      emit('end', detail.job)
      if (detail.job.status === 'failed') {
        await nextTick()
        terminal.value?.scrollIntoView({ block: 'nearest' })
      }
      return
    }
  } catch (cause) {
    if (disposed) return
    error.value = `无法更新采集日志，正在重试。${errorMessage(cause)}`
  }
  timer = window.setTimeout(refresh, 1200)
}

async function gripper(command: GripperCommand) {
  try {
    await studio.setGripper(props.job.id, command)
  } catch {
    // API 客户端统一报错，不重试夹爪动作。
  }
}

onMounted(refresh)
onUnmounted(() => {
  disposed = true
  window.clearTimeout(timer)
})
</script>

<template>
  <section v-panel-size data-layout-id="record-terminal" ref="terminal" class="panel">
    <header class="panel-head">
      <span class="panel-title">采集终端</span>
      <StatusPill :status="job.status" />
    </header>
    <div class="panel-body">
      <RecordKeys
        v-if="job.status === 'running' && !closing" :job="job" @closing="closeControls"
        @gripper="gripper" @cameras="emit('cameras', $event)"
      />
      <p v-else-if="job.status === 'running'" role="status">控制已结束，采集任务正在收尾。请现场确认从臂失能状态。</p>
      <p v-if="error" class="error-text">{{ error }}</p>
      <p v-if="job.status === 'failed'" class="error-text" role="alert">
        采集失败{{ job.returncode != null ? '（退出码 ' + job.returncode + '）' : '' }}，请查看下方终端输出。
      </p>
      <LogPanel :text="log" :live="job.status === 'running'" :label="job.id + ' / console.log'" />
      <RouterLink class="note" :to="{ path: '/jobs', query: { id: job.id } }">查看完整运行记录</RouterLink>
    </div>
  </section>
</template>

<style scoped>
.panel-body { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; overflow-wrap: anywhere; }
:deep(.log-panel pre) { min-height: 160px; max-height: 48vh; }
:deep(.log-toolbar) { flex-wrap: wrap; gap: 6px; }
</style>
