import type { JobDetail, JobSummary } from '../types'

/** 任务详情：在基础详情上补充完整日志文件的字节数，用于 SSE 续传偏移。 */
export interface JobDetailData extends JobDetail {
  log_size: number
}

export interface JobFilters {
  action: string
  status: string
  policy: string
}

/** `GET /api/jobs?limit=&offset=` 的分页返回。 */
export interface JobPage {
  items: JobSummary[]
  total: number
  limit: number
  offset: number
}

/** 任务输出目录下 output/result.json 的结构，字段由任务类型决定。 */
export interface JobResult {
  schema_version?: string | number
  action?: string
  status?: string
  summary?: Record<string, unknown>
  metrics?: Record<string, unknown>
  artifacts?: unknown
  quality?: Record<string, unknown>
  dataset?: Record<string, unknown>
  config?: Record<string, unknown>
  versions?: Record<string, unknown>
  [key: string]: unknown
}

/** `GET /api/jobs/{id}/result` 的返回；结果文件缺失时 available=false。 */
export interface JobResultEnvelope {
  available: boolean
  result?: JobResult | null
  error?: string | null
}
