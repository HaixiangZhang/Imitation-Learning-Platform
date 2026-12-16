/**
 * 相机扫描 / 测试 / 绑定与采集前硬件预检接口。
 *
 * 扫描和测试会打开真实设备，超时放宽到 20 秒；错误由调用方就地展示，
 * 这里统一用 silent 避免和页面内的错误提示重复弹 toast。
 */

import { api } from './client'
import type {
  CameraBindRequest,
  CameraBindResult,
  CameraScanResult,
  CameraTestRequest,
  CameraTestResult,
  CameraUnbindRequest,
  CameraUnbindResult,
  PreflightResult,
} from './types/camera'

const DEVICE_TIMEOUT_MS = 20_000

export function scanCameras() {
  return api.get<CameraScanResult>('/cameras/scan', {
    timeoutMs: DEVICE_TIMEOUT_MS,
    silent: true,
  })
}

export function testCamera(payload: CameraTestRequest) {
  return api.post<CameraTestResult>('/cameras/test', payload, {
    timeoutMs: DEVICE_TIMEOUT_MS,
    silent: true,
  })
}

export function bindCamera(payload: CameraBindRequest) {
  return api.post<CameraBindResult>('/cameras/bind', payload, { silent: true })
}

export function unbindCamera(payload: CameraUnbindRequest) {
  return api.post<CameraUnbindResult>('/cameras/unbind', payload, { silent: true })
}

export function preflightHardware(config: Record<string, unknown>) {
  return api.post<PreflightResult>('/hardware/preflight', { config })
}
