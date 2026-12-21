import { computed, onMounted, ref, shallowRef } from 'vue'

import { api } from '../api/client'
import type { JobDetail, JobSummary, MetricPoint } from '../api/types'
import { errorMessage } from '../lib/format'

function numeric(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

export function useTrainingCurve() {
  const jobs = shallowRef<JobSummary[]>([])
  const id = ref('')
  const metrics = shallowRef<MetricPoint[]>([])
  const loading = ref(false)
  const error = ref('')
  const selected = ref('')
  let revision = 0

  async function load(refreshList = false) {
    const request = ++revision
    loading.value = true
    metrics.value = []
    error.value = ''
    try {
      if (refreshList) {
        const items = await api.get<JobSummary[]>('/jobs?action=train', { silent: true })
        if (request !== revision) return
        jobs.value = items.filter(item => item.action === 'train')
        if (!jobs.value.some(job => job.id === id.value)) id.value = jobs.value[0]?.id ?? ''
      }
      if (!id.value) return
      const detail = await api.get<JobDetail>('/jobs/' + encodeURIComponent(id.value), { silent: true })
      if (request !== revision) return
      metrics.value = detail.metrics.filter(row => row && typeof row === 'object' && !Array.isArray(row))
    } catch (cause) {
      if (request === revision) error.value = errorMessage(cause)
    } finally {
      if (request === revision) loading.value = false
    }
  }
  onMounted(() => load(true))

  const keys = computed(() => {
    const fields = new Set<string>()
    for (const row of metrics.value) {
      for (const [key, value] of Object.entries(row)) {
        if (key !== 'step' && numeric(value)) fields.add(key)
      }
    }
    return Array.from(fields)
  })
  const active = computed(() =>
    [selected.value, 'val_mse', 'loss'].find(key => keys.value.includes(key)) ?? keys.value[0],
  )
  const series = computed(() => {
    const values = metrics.value.flatMap(row => {
      const value = row[active.value]
      return numeric(value) ? [{ step: row.step, value, log: row.source === 'log' }] : []
    })
    // 缺少精确步数时整条曲线都按采样序号显示。
    const byStep = values.every(row => numeric(row.step))
    const points = values.map((row, index) => ({ x: byStep ? Number(row.step) : index + 1, y: row.value }))
    if (byStep) points.sort((a, b) => a.x - b.x)
    return { points, log: values.some(row => row.log), axis: byStep ? '训练步数' : '采样序号' }
  })
  const running = computed(() => jobs.value.find(job => job.id === id.value)?.status === 'running')
  return { jobs, id, running, loading, error, load, keys, selected, active, series }
}
