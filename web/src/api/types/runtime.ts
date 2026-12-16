export interface RuntimePython {
  executable: string
  version: string
  implementation?: string
}

export interface RuntimeGpu {
  available: boolean
  devices?: string[]
  cuda?: string | null
  error?: string
}

export interface RuntimePort {
  path: string
  name?: string
  exists: boolean
  symlink?: boolean
  target?: string | null
  mtime?: number | null
  configured?: boolean
}

export interface RuntimeCamera {
  name: string
  type?: string
  device?: string | number | null
  exists?: boolean | null
  width?: number
  height?: number
  fps?: number
}

export interface RuntimeInfo {
  python: RuntimePython
  project_root: string
  offline: boolean
  packages: Record<string, string | null>
  gpu: RuntimeGpu
  serial_ports: RuntimePort[]
  cameras: RuntimeCamera[]
  config_error?: string
}
