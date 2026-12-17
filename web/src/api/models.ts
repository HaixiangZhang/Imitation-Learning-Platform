/**
 * 底模扫描与保存接口。
 *
 * 扫描会读本地 models/ 目录判断底模是否完整；`ok: false` 属于业务结果而不是
 * 请求失败，调用方就地展示 `detail`，这里统一用 silent 避免重复弹 toast。
 */

import { api } from './client'
import type { ModelApplyRequest, ModelApplyResult, ModelScanResult } from './types/model'

export function scanModels(policy: string) {
  return api.get<ModelScanResult>(`/models/scan?policy=${encodeURIComponent(policy)}`, {
    silent: true,
  })
}

export function applyModel(payload: ModelApplyRequest) {
  return api.post<ModelApplyResult>('/models/apply', payload, { silent: true })
}
