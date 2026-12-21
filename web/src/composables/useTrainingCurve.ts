import { computed, onMounted, ref, shallowRef } from 'vue'

import { api, ApiError } from '../api/client'
import type { JobDetail, MetricPoint } from '../api/types'
import { errorMessage } from '../lib/format'

interface TrainingRun {
  id: string
  job_id: string | null
  folder: string | null
  policy: string
  status: string
}

function numeric(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function metricKeys(rows: MetricPoint[]) {
  const fields = new Set<string>()
  for (const row of rows) {
    if (!row || typeof row !== 'object' || Array.isArray(row)) continue
    for (const [key, value] of Object.entries(row)) {
      if (key !== 'step' && numeric(value)) fields.add(key)
    }
  }
  return Array.from(fields)
}

export function useTrainingCurve() {
  const runs = shallowRef<TrainingRun[]>([])
  const id = ref('')
  const run = computed(() => runs.value.find(item => item.id === id.value))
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
        const items = await api.get<TrainingRun[]>('/training-runs', { silent: true })
        if (request !== revision) return
        // 作业被清理后，仍可通过模型目录找回此前选择。
        const folder = run.value?.folder
        const match = items.find(item => item.id === id.value)
          ?? items.find(item => folder && item.folder === folder)
        runs.value = items
        id.value = match?.id ?? items[0]?.id ?? ''
      }
      const item = run.value
      if (!item) return
      let rows: MetricPoint[] = []
      if (item.job_id) {
        try {
          const detail = await api.get<JobDetail>('/jobs/' + encodeURIComponent(item.job_id), { silent: true })
          rows = detail.metrics
        } catch (cause) {
          if (!item.folder || !(cause instanceof ApiError && cause.status === 404)) throw cause
        }
      }
      if (request !== revision) return
      if (item.folder && !metricKeys(rows).length) {
        const path = '/training-runs/metrics?folder=' + encodeURIComponent(item.folder)
        const data = await api.get<Pick<JobDetail, 'metrics'>>(path, { silent: true })
        rows = data.metrics
      }
      if (request === revision) metrics.value = rows
    } catch (cause) {
      if (request === revision) error.value = errorMessage(cause)
    } finally {
      if (request === revision) loading.value = false
    }
  }
  onMounted(() => load(true))

  const keys = computed(() => metricKeys(metrics.value))
  const active = computed(() =>
    [selected.value, 'val_mse', 'loss'].find(key => keys.value.includes(key)) ?? keys.value[0],
  )
  const series = computed(() => {
    const values = metrics.value.flatMap(row => {
      const value = row?.[active.value]
      return numeric(value) ? [{ step: row.step, value, log: row.source === 'log' }] : []
    })
    // 缺少精确步数时整条曲线都按采样序号显示。
    const byStep = values.every(row => numeric(row.step))
    const points = values.map((row, index) => ({ x: byStep ? Number(row.step) : index + 1, y: row.value }))
    if (byStep) points.sort((a, b) => a.x - b.x)
    return { points, log: values.some(row => row.log), axis: byStep ? '训练步数' : '采样序号' }
  })
  return { runs, run, id, loading, error, load, keys, selected, active, series }
}
