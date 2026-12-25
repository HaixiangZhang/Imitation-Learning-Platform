/**
 * 底模扫描与保存接口类型。
 *
 * 与后端 `/api/models/*` 契约保持一致：`scan` 扫描 models/ 下已下载的底模，
 * `apply` 把选中的路径写入对应 policy 组。
 */

/** 单条模型检查结果；`configured` 与 `candidates` 共用。 */
export interface ModelCheck {
  name: string
  path: string
  status: 'ok' | 'missing' | 'incomplete'
  detail: string
  warning?: string
  size_bytes?: number
}

export interface ModelCandidate {
  latest?: string
  name: string
  path: string
  status: 'ok' | 'incomplete'
  detail: string
  warning?: string
  size_bytes?: number
}

/** `GET /api/models/scan?policy=<policy>`：只读扫描，不会写配置。 */
export interface ModelScanResult {
  policy: string
  models_dir: string
  expected: string | null
  suggested: string | null
  configured: ModelCheck | null
  candidates: ModelCandidate[]
  needs_pretrained: boolean
}

/** `POST /api/models/apply`：校验路径并按需写入 policy 组。 */
export interface ModelApplyRequest {
  policy: string
  path?: string
  save: boolean
}

export interface ModelApplyResult {
  ok: boolean
  policy: string
  path: string
  status: 'ok' | 'missing' | 'incomplete'
  detail: string
  saved: boolean
  file: string | null
  backup: string | null
}

export interface TrainingInputs {
  policy: string
  pretrained: string | null
  root: string | null
  train_fraction?: number
  sharding?: boolean
  allow_sharding?: boolean
}

export interface TrainingRecommendation {
  values: Record<string, number | string | boolean>
  mode?: 'cpu' | 'single' | 'parallel' | 'sharded' | 'unavailable'
  gpus?: Array<{ index: number; name: string; free_mib: number; total_mib: number }>
  selected_gpus?: number[]
  summary: string
  reasons: string[]
  warnings: string[]
}
