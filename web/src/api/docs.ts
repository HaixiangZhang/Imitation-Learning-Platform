/**
 * 文档中心接口：列出、读取、保存 docs/ 下一层的 Markdown。
 *
 * 保存由后端先备份原文件再原子替换，`backup` 是备份路径，可直接展示给用户。
 * 读取/保存失败由调用方就地提示，这里统一 silent 避免重复弹 toast。
 */

import { api } from './client'
import type { DocContent, DocFileList, DocSaveResult } from './types/docs'

export function listDocs() {
  return api.get<DocFileList>('/docs', { silent: true })
}

export function readDoc(name: string) {
  return api.get<DocContent>(`/docs/${encodeURIComponent(name)}`, { silent: true })
}

export function saveDoc(name: string, content: string) {
  return api.post<DocSaveResult>(`/docs/${encodeURIComponent(name)}`, { content }, { silent: true })
}
