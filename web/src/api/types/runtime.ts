export interface RuntimePackage {
  name: string
  version?: string | null
  installed?: boolean
}

export interface RuntimeDevice {
  name?: string
  memory?: string | null
}

export interface RuntimeGpu {
  available: boolean
  driver?: string | null
  cuda?: string | null
  devices?: RuntimeDevice[]
}

export interface RuntimePort {
  name?: string
  path: string
  exists: boolean
  detail?: string | null
}

export interface RuntimeCamera {
  name?: string
  device?: string | number | null
  width?: number | null
  height?: number | null
  fps?: number | null
  exists?: boolean
}

export interface RuntimeInfo {
  ok?: boolean
  interpreter?: string
  executable?: string
  python_version?: string
  platform?: string
  project_root?: string
  offline?: boolean
  packages?: RuntimePackage[]
  gpu?: RuntimeGpu | null
  serial?: RuntimePort[]
  cameras?: RuntimeCamera[]
  generated_at?: number
}
