export interface QualityFps {
  dataset?: number
  record?: number
  cameras?: Record<string, number>
}

export interface QualityEpisodes {
  count?: number
  lengths?: Record<string, number>
  bad?: number[]
  min_frames?: number
}

export interface QualityReport {
  ok?: boolean
  checked_at?: number
  root?: string | null
  fps?: QualityFps
  episodes?: QualityEpisodes
  fingerprint?: string
  errors?: string[]
  warnings?: string[]
}

export interface DatasetSplit {
  train?: number[]
  val?: number[]
  test?: number[]
}

export interface QualityManifest {
  dataset?: {
    repo_id?: string
    root?: string | null
    fingerprint?: string | null
    episodes?: number | null
  }
  task?: { instruction?: string }
  record?: {
    fps?: number
    episodes?: number
    operator?: string
    scene?: string
    notes?: string
  }
  quality?: { ok?: boolean; errors?: string[]; warnings?: string[] }
  created_at?: number
  split?: DatasetSplit | null
}

export interface DatasetQuality {
  path: string
  exists: boolean
  source?: string | null
  message?: string
  quality?: QualityReport | null
  manifest?: QualityManifest | null
  split?: DatasetSplit | null
  warnings?: string[]
}
