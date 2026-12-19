import { reactive, watch, type Ref } from 'vue'

import type { ConfigParam } from '../api/types/config'

export type FieldType = 'text' | 'number' | 'json' | 'select' | 'boolean'

export interface FieldSpec {
  key: string
  label: string
  type?: FieldType
  help?: string
  placeholder?: string
  options?: string[]
  wide?: boolean
  blank?: boolean
}

export type FieldTag = 'policy' | 'tune' | 'shared'

export function getByPath(source: Record<string, any>, path: string): unknown {
  return path.split('.').reduce<any>((node, part) => (node == null ? undefined : node[part]), source)
}

export function fieldTag(key: string): FieldTag {
  if (/^(policy|processor|backend)\./.test(key)) return 'policy'
  if (/^(train|inference)\./.test(key)) return 'tune'
  return 'shared'
}

export function tagText(key: string): string {
  return { policy: '策略', tune: '调优', shared: '共享' }[fieldTag(key)]
}

export function useConfigForm(fields: FieldSpec[], config: Ref<Record<string, any>>) {
  const values = reactive<Record<string, any>>({})

  function reset() {
    for (const field of fields) {
      const raw = field.blank ? '' : getByPath(config.value, field.key)
      values[field.key] = field.type === 'json' ? JSON.stringify(raw ?? {}, null, 2) : raw ?? ''
    }
  }

  watch(config, reset, { immediate: true, deep: true })

  function collect(): Record<string, unknown> {
    const result: Record<string, unknown> = {}
    for (const field of fields) {
      let value = values[field.key]
      if (field.type === 'json') {
        try {
          value = JSON.parse(value || '{}')
        } catch {
          throw new Error(`${field.label} 不是合法 JSON`)
        }
      }
      if (typeof value === 'string' && value.trim() === '') value = null
      const original = getByPath(config.value, field.key)
      if (JSON.stringify(value) !== JSON.stringify(original)) {
        result[field.key] = value
      }
    }
    return result
  }

  return { values, reset, collect }
}

/** 参数树过滤条件。`all` 表示不按 tag 过滤。 */
export interface ParamFilter {
  text: string
  tag: 'all' | FieldTag
  file: string
  onlyChanged: boolean
}

export function emptyFilter(): ParamFilter {
  return { text: '', tag: 'all', file: '', onlyChanged: false }
}

export function filterActive(filter: ParamFilter): boolean {
  return Boolean(filter.text.trim()) || filter.tag !== 'all' || Boolean(filter.file) || filter.onlyChanged
}

export function filterParams(
  params: ConfigParam[],
  filter: ParamFilter,
  changed: Set<string>,
): ConfigParam[] {
  const text = filter.text.trim().toLowerCase()
  return params.filter((param) => {
    if (filter.tag !== 'all' && param.tag !== filter.tag) return false
    if (filter.file && param.file !== filter.file) return false
    if (filter.onlyChanged && !changed.has(param.path)) return false
    if (!text) return true
    return (
      param.path.toLowerCase().includes(text) ||
      param.file.toLowerCase().includes(text) ||
      param.local_path.toLowerCase().includes(text) ||
      String(param.value ?? '').toLowerCase().includes(text)
    )
  })
}

/** 参数值比较用的稳定序列化，用于判断参数是否被修改。 */
export function valueKey(value: unknown): string {
  return JSON.stringify(value ?? null)
}

export type DiffKind = 'same' | 'add' | 'remove'

export interface DiffLine {
  kind: DiffKind
  mine: string | null
  theirs: string | null
  mineLine: number | null
  theirsLine: number | null
}

const DIFF_LIMIT = 4_000_000

/** 行级 LCS diff，`mine` 为本地草稿，`theirs` 为磁盘内容。 */
export function diffLines(mine: string, theirs: string): DiffLine[] {
  const left = mine.split('\n')
  const right = theirs.split('\n')
  if (left.length * right.length > DIFF_LIMIT) {
    return [
      ...left.map<DiffLine>((line, index) => ({
        kind: 'remove',
        mine: line,
        theirs: null,
        mineLine: index + 1,
        theirsLine: null,
      })),
      ...right.map<DiffLine>((line, index) => ({
        kind: 'add',
        mine: null,
        theirs: line,
        mineLine: null,
        theirsLine: index + 1,
      })),
    ]
  }

  const columns = right.length + 1
  const table = new Uint32Array((left.length + 1) * columns)
  for (let row = left.length - 1; row >= 0; row -= 1) {
    for (let column = right.length - 1; column >= 0; column -= 1) {
      table[row * columns + column] =
        left[row] === right[column]
          ? table[(row + 1) * columns + column + 1] + 1
          : Math.max(table[(row + 1) * columns + column], table[row * columns + column + 1])
    }
  }

  const lines: DiffLine[] = []
  let row = 0
  let column = 0
  while (row < left.length && column < right.length) {
    if (left[row] === right[column]) {
      lines.push({
        kind: 'same',
        mine: left[row],
        theirs: right[column],
        mineLine: row + 1,
        theirsLine: column + 1,
      })
      row += 1
      column += 1
    } else if (table[(row + 1) * columns + column] >= table[row * columns + column + 1]) {
      lines.push({ kind: 'remove', mine: left[row], theirs: null, mineLine: row + 1, theirsLine: null })
      row += 1
    } else {
      lines.push({ kind: 'add', mine: null, theirs: right[column], mineLine: null, theirsLine: column + 1 })
      column += 1
    }
  }
  while (row < left.length) {
    lines.push({ kind: 'remove', mine: left[row], theirs: null, mineLine: row + 1, theirsLine: null })
    row += 1
  }
  while (column < right.length) {
    lines.push({ kind: 'add', mine: null, theirs: right[column], mineLine: null, theirsLine: column + 1 })
    column += 1
  }
  return lines
}
