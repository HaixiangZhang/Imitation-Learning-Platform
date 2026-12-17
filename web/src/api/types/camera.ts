/**
 * 相机扫描 / 测试 / 绑定与硬件预检接口类型。
 *
 * 与后端 `/api/cameras/*`、`/api/hardware/preflight` 的契约保持一致；
 * 通用配置、视频流类型仍定义在 `api/types.ts`。
 */

/** `GET /api/cameras/scan` 返回的单个候选相机。 */
export interface CameraScanEntry {
  id: string
  label: string
  device: string
  index?: number | null
  width: number
  height: number
  fps: number
  backend?: string | null
  configured?: boolean
}

export interface CameraScanResult {
  cameras: CameraScanEntry[]
  configured: string[]
  warning?: string
}

/** `POST /api/cameras/test`：打开设备抓取一帧，不会写入配置。 */
export interface CameraTestRequest {
  device: string
  width?: number
  height?: number
  fps?: number
}

export interface CameraTestResult {
  ok: boolean
  /** data:image/jpeg;base64,... 数据 URL。 */
  image: string
  width: number
  height: number
  fps: number
  message?: string
}

/** `POST /api/cameras/bind`：写入 configs/camera 组。 */
export interface CameraBindRequest {
  group?: string
  name: string
  device: string
  width: number
  height: number
  fps: number
  backend?: string
}

export interface CameraBindResult {
  ok: boolean
  file: string
  name: string
  keys: string[]
  restart_required: boolean
}

/** `POST /api/cameras/unbind`：从 configs/camera 组移除已绑定相机。 */
export interface CameraUnbindRequest {
  group?: string
  name: string
}

export interface CameraUnbindResult {
  ok: boolean
  file: string
  name: string
  keys: string[]
  restart_required: boolean
}

/** `POST /api/hardware/preflight` 的单条检查项。 */
export interface HardwareCheck {
  name: string
  ok: boolean
  message: string
  missing?: string[]
}

export interface PreflightResult {
  ok: boolean
  checks: HardwareCheck[]
}
