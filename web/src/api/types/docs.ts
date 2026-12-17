export interface DocFile {
  name: string
  size: number
  modified: number
}

export interface DocFileList {
  files: DocFile[]
}

export interface DocContent {
  name: string
  content: string
  modified: number
}

export interface DocSaveResult {
  ok: boolean
  name: string
  modified: number
  /** 后端保存前的备份路径，例如 var/docs-backups/API.md.20261217-165912 */
  backup: string
}
