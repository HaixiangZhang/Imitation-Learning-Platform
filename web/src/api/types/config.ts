/**
 * 配置中心接口类型。
 *
 * workspace / preview / patch 的既有形状定义在 `api/types.ts`，这里只为配置中心
 * 单独使用的接口（影响范围、保存结果、冲突）补充类型，避免两处定义漂移。
 */

import type { Config } from '../types'

export type {
  Config,
  ConfigFileSource,
  ConfigKind,
  ConfigParam,
  ConfigPatchResult,
  ConfigPreviewResult,
  ConfigWorkspace,
} from '../types'

/** `GET /api/config/impact?path=`：某份配置文件被哪些策略引用。 */
export interface ConfigImpact {
  policy_errors?: Record<string, string>
  path: string
  policies: string[]
  shared: boolean
}

export interface ConfigSaveFile {
  path: string
  hash: string
}

/** `POST /api/config/save` 成功后的返回。 */
export interface ConfigSaveResult {
  policy: string
  config: Config
  backup: string
  files: ConfigSaveFile[]
}

/** 保存返回 409 时，本地草稿与磁盘内容的差异。 */
export interface ConfigConflictFile {
  path: string
  name: string
  mine: string
  theirs: string
}

export interface ConfigConflict {
  message: string
  files: ConfigConflictFile[]
}
