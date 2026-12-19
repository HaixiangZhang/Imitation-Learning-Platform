import type { components } from './types/jobs.generated'

export type Action = 'record' | 'inspect' | 'train' | 'inference' | 'remote' | 'evaluate'

export type JobStatus = 'running' | 'completed' | 'failed' | 'stopped' | 'interrupted' | 'unknown'

export type JobSummary = components['schemas']['JobSummary']

export type GripperCommand = 'open' | 'close' | 'toggle'

export interface MetricPoint {
  [key: string]: number | string
}

export interface JobDetail {
  job: JobSummary
  log: string
  metrics: MetricPoint[]
  artifacts: string[]
}

export interface LaunchPayload {
  action: Action
  policy: string
  overrides?: Record<string, unknown>
  trials?: string
  confirm?: boolean
  local_mode?: 'offline' | 'preview' | 'execute'
  execute_remote?: boolean
  remote_token?: string
}

export interface CommandPayload {
  action: Action
  policy: string
  overrides?: Record<string, unknown>
  trials?: string
}

export interface CommandResult {
  argv: string[]
  multiline?: string
  display: string
}

export interface TerminalResult {
  ok: boolean
  terminal: string
  display: string
}

export interface DatasetPreviewNode {
  name: string
  type: 'dir' | 'file'
  size?: number | null
  children?: DatasetPreviewNode[]
}

export interface DatasetPreview {
  exists: boolean
  path: string
  name?: string
  message?: string
  stats?: { label: string; value: string }[]
  features?: { key: string; dtype: string; shape: string }[]
  tasks?: string[]
  tree?: DatasetPreviewNode[]
  truncated?: boolean
}

export interface DatasetScanEntry {
  delete_revision?: string | null
  name: string
  path: string
  episodes: number | null
  frames: number | null
  fps: number | null
  robot_type: string
  updated: number | null
}

export interface DatasetScan {
  root: string
  relative_root: string
  exists: boolean
  datasets: DatasetScanEntry[]
}

export interface Artifacts {
  dataset: {
    path: string
    exists: boolean
    episodes: number | null
    frames: number | null
  }
  weights: {
    path: string
    exists: boolean
    count: number
    latest: string | null
  }
  jobs: { path: string; count: number }
  configs: { path: string; files: number }
}

export type Config = Record<string, any>

export type ConfigKind = 'string' | 'number' | 'boolean' | 'null' | 'map' | 'list'

export interface ConfigParam {
  path: string
  file: string
  local_path: string
  line: number
  column: number
  value: unknown
  kind: ConfigKind
  tag: 'policy' | 'tune' | 'shared'
  editable: boolean
  protected: boolean
  shared: boolean
  used_by: string[]
}

export interface ConfigFileSource {
  path: string
  name: string
  content: string
  hash: string
}

export interface ConfigWorkspace {
  policy_errors?: Record<string, string>
  policy: string
  policies: string[]
  config: Config
  params: ConfigParam[]
  files: ConfigFileSource[]
}

export interface ConfigPreviewResult {
  policy_errors?: Record<string, string>
  ok: boolean
  config?: Config
  params?: ConfigParam[]
  error?: string
}

export interface ConfigPatchResult {
  content: string
  line: number
  column: number
}

export interface StreamCamera {
  name: string
  device: string | number | null
  width: number
  height: number
  fps: number
  state: string
  message: string
  frames: number
  last_frame_age: number | null
  viewers: number
}

export interface StreamInfo {
  occupied?: boolean
  enabled: boolean
  mode: string
  transport: string
  fps: number
  max_width: number
  remote: { enabled: boolean; push_url: string; error: string }
  ingest: { enabled: boolean; token_required: boolean }
  cameras: StreamCamera[]
}
