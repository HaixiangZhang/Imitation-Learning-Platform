import { computed, onScopeDispose, reactive, ref } from 'vue'

import { api } from '../api/client'
import type {
  ConfigConflict,
  ConfigConflictFile,
  ConfigImpact,
  ConfigKind,
  ConfigParam,
  ConfigPatchResult,
  ConfigPreviewResult,
  ConfigSaveResult,
  ConfigWorkspace,
} from '../api/types/config'
import { valueKey } from '../lib/config'
import { errorMessage } from '../lib/format'
import { useToast } from './useToast'

type Workspace = ConfigWorkspace & { policy_variants?: Record<string, Record<string, unknown>> }

export interface EditorFile {
  path: string
  name: string
  content: string
  saved: string
  hash: string
}

function kindOf(value: unknown): ConfigKind {
  if (value === null) return 'null'
  if (typeof value === 'boolean') return 'boolean'
  if (typeof value === 'number') return 'number'
  return 'string'
}

function workspacePath(target: string): string {
  return `/config/workspace?policy=${encodeURIComponent(target)}`
}

export function useConfigEditor() {
  const toast = useToast()
  const policy = ref('')
  const policies = ref<string[]>([])
  const variants = ref<NonNullable<Workspace['policy_variants']>>({})
  const policyErrors = ref<Record<string, string>>({})
  const params = ref<ConfigParam[]>([])
  const files = reactive<Record<string, EditorFile>>({})
  const tabs = ref<string[]>([])
  const activePath = ref('')
  const selectedPath = ref('')
  const loading = ref(false)
  const saving = ref(false)
  const previewError = ref('')
  const conflict = ref<ConfigConflict | null>(null)
  const cursor = reactive({ line: 1, column: 1 })
  const baseline = ref<Record<string, string>>({})

  let timer = 0
  let sequence = 0

  const dirty = computed(() =>
    Object.values(files).filter((file) => file.content !== file.saved),
  )
  const activeFile = computed(() => files[activePath.value])
  const tabFiles = computed(() =>
    tabs.value
      .map((path) => files[path])
      .filter((file): file is EditorFile => Boolean(file)),
  )
  /** 值与加载（或上次保存）时不同的参数路径，用于“只看已修改”。 */
  const modified = computed(() => {
    const changed = new Set<string>()
    for (const param of params.value) {
      const base = baseline.value[param.path]
      if (base === undefined || base !== valueKey(param.value)) changed.add(param.path)
    }
    return changed
  })
  const conflictPaths = computed(
    () => new Set((conflict.value?.files ?? []).map((file) => file.path)),
  )

  function snapshot() {
    baseline.value = Object.fromEntries(
      params.value.map((param) => [param.path, valueKey(param.value)]),
    )
  }

  function openFile(path: string) {
    if (!files[path]) return
    if (!tabs.value.includes(path)) tabs.value.push(path)
    activePath.value = path
  }

  function closeTab(path: string) {
    const index = tabs.value.indexOf(path)
    if (index < 0) return
    tabs.value.splice(index, 1)
    if (activePath.value !== path) return
    const next = tabs.value[index] ?? tabs.value[index - 1] ?? ''
    activePath.value = next
  }

  async function load(target = policy.value) {
    loading.value = true
    conflict.value = null
    try {
      const workspace = await api.get<Workspace>(workspacePath(target))
      window.clearTimeout(timer)
      sequence++
      variants.value = workspace.policy_variants ?? {}
      policy.value = workspace.policy
      policies.value = workspace.policies
      policyErrors.value = workspace.policy_errors ?? {}
      params.value = workspace.params
      for (const key of Object.keys(files)) delete files[key]
      for (const source of workspace.files) {
        files[source.path] = {
          path: source.path,
          name: source.name,
          content: source.content,
          saved: source.content,
          hash: source.hash,
        }
      }
      tabs.value = tabs.value.filter((path) => files[path])
      if (!tabs.value.length) {
        const first = workspace.params[0]?.file ?? workspace.files[0]?.path
        if (first) tabs.value.push(first)
      }
      if (!tabs.value.includes(activePath.value)) activePath.value = tabs.value[0] ?? ''
      selectedPath.value = ''
      previewError.value = ''
      snapshot()
    } catch (cause) {
      const message = errorMessage(cause)
      toast.push('error', message)
      if (!policies.value.length) {
        // 首次打开时默认策略可能已损坏，仍允许切换至其他策略。
        policies.value = await api.get<string[]>('/policies').catch(() => [])
        if (policies.value.includes(target)) policyErrors.value = { [target]: message }
      }
    } finally {
      loading.value = false
    }
  }

  function select(param: ConfigParam) {
    selectedPath.value = param.path
    openFile(param.file)
  }

  function setContent(path: string, content: string) {
    const file = files[path]
    if (!file || file.content === content) return
    file.content = content
    schedulePreview()
  }

  async function patchParam(param: ConfigParam, raw: unknown) {
    const file = files[param.file]
    if (!file || !param.editable) return
    let value: unknown = raw
    if (param.kind === 'number') {
      const number = Number(raw)
      if (raw === '' || raw === null || Number.isNaN(number)) {
        toast.push('error', `${param.path} 需要数字`)
        return
      }
      value = number
    } else if (param.kind === 'boolean') {
      value = raw === true || raw === 'true'
    } else if (param.kind === 'null') {
      value = raw === '' || raw === 'null' ? null : raw
    }
    try {
      const result = await api.post<ConfigPatchResult>('/config/patch', {
        file: param.file,
        path: param.local_path,
        value,
        content: file.content,
      })
      file.content = result.content
      param.value = value
      param.kind = kindOf(value)
      param.line = result.line
      param.column = result.column
      schedulePreview()
    } catch (cause) {
      toast.push('error', errorMessage(cause))
    }
  }

  function schedulePreview() {
    window.clearTimeout(timer)
    timer = window.setTimeout(runPreview, 260)
  }

  async function runPreview() {
    if (!dirty.value.length) {
      previewError.value = ''
      return
    }
    const current = ++sequence
    try {
      const result = await api.post<ConfigPreviewResult>('/config/preview', {
        policy: policy.value,
        files: Object.fromEntries(dirty.value.map((file) => [file.path, file.content])),
      })
      if (current !== sequence) return
      previewError.value = result.ok ? '' : result.error ?? '配置不合法'
      if (result.policy_errors) policyErrors.value = result.policy_errors
      if (result.ok && result.params) params.value = result.params
    } catch (cause) {
      if (current !== sequence) return
      previewError.value = errorMessage(cause)
    }
  }

  /** 保存前查询共享文件影响范围；只返回被多个策略引用的文件。 */
  async function fetchSharedImpact(): Promise<ConfigImpact[]> {
    let failed = false
    const results = await Promise.all(
      dirty.value.map(async (file) => {
        try {
          const impact = await api.get<ConfigImpact>(
            `/config/impact?path=${encodeURIComponent(file.path)}`,
          )
          if (impact.policy_errors) policyErrors.value = impact.policy_errors
          return impact.shared ? impact : null
        } catch {
          failed = true
          return null
        }
      }),
    )
    if (failed) toast.push('error', '共享文件影响范围读取失败，本次保存未做共享确认')
    return results.filter((item): item is ConfigImpact => Boolean(item))
  }

  /** 保存失败时用磁盘 hash 对比本地 hash，判断是否真的发生了并发冲突。 */
  async function detectConflict(): Promise<ConfigConflict | null> {
    if (!dirty.value.length) return null
    let workspace: ConfigWorkspace
    try {
      workspace = await api.get<ConfigWorkspace>(workspacePath(policy.value))
    } catch {
      return null
    }
    const disk = new Map(workspace.files.map((source) => [source.path, source]))
    const conflicts: ConfigConflictFile[] = []
    for (const file of dirty.value) {
      const remote = disk.get(file.path)
      if (!remote || remote.hash === file.hash) continue
      conflicts.push({
        path: file.path,
        name: file.name,
        mine: file.content,
        theirs: remote.content,
      })
    }
    if (!conflicts.length) return null
    return {
      message: '配置文件已被其他修改（' + conflicts.map((file) => file.path).join(', ') + '）',
      files: conflicts,
    }
  }

  function applySaved(result: ConfigSaveResult, saved: EditorFile[]) {
    const hashes = new Map(result.files.map((item) => [item.path, item.hash]))
    for (const item of saved) {
      const file = files[item.path]
      if (!file) continue
      file.saved = item.content
      const hash = hashes.get(item.path)
      if (hash) file.hash = hash
    }
    previewError.value = ''
    snapshot()
  }

  async function save() {
    if (!dirty.value.length || saving.value) return
    const pending = dirty.value
    saving.value = true
    try {
      const result = await api.post<ConfigSaveResult>('/config/save', {
        policy: policy.value,
        files: pending.map((file) => ({
          path: file.path,
          content: file.content,
          hash: file.hash,
        })),
      })
      conflict.value = null
      applySaved(result, pending)
      const savedPolicy = policy.value
      void api.get<Workspace>(workspacePath(savedPolicy), { silent: true }).then(workspace => {
        if (policy.value === savedPolicy) variants.value = workspace.policy_variants ?? {}
      }).catch(() => toast.push('info', '策略差异暂未更新，请重新加载。'))
      toast.push('ok', `配置已保存，备份到 ${result.backup}`)
    } catch (cause) {
      const pendingConflict = await detectConflict()
      if (pendingConflict) {
        conflict.value = pendingConflict
        return
      }
      const message = errorMessage(cause)
      previewError.value = message
      toast.push('error', message)
    } finally {
      saving.value = false
    }
  }

  /** 冲突恢复：放弃本地修改，直接回到磁盘状态。 */
  async function resolveConflict() {
    conflict.value = null
    await load(policy.value)
    toast.push('info', '已重新加载磁盘内容')
  }

  /** 冲突恢复：保留本地修改，刷新 hash 后覆盖磁盘。 */
  async function keepMine() {
    let workspace: ConfigWorkspace
    try {
      workspace = await api.get<ConfigWorkspace>(workspacePath(policy.value))
    } catch (cause) {
      toast.push('error', errorMessage(cause))
      return
    }
    for (const source of workspace.files) {
      const file = files[source.path]
      if (file) file.hash = source.hash
    }
    conflict.value = null
    await save()
  }

  function dismissConflict() {
    conflict.value = null
  }

  async function setPolicy(value: string) {
    if (value === policy.value) return
    if (dirty.value.length && !window.confirm('有未保存的修改，切换策略会丢弃它们。继续？')) return
    await load(value)
  }

  async function reload() {
    if (dirty.value.length && !window.confirm('有未保存的修改，重新加载会丢弃它们。继续？')) return
    await load(policy.value)
  }

  onScopeDispose(() => window.clearTimeout(timer))

  return {
    policy,
    policies,
    policyErrors,
    variants,
    params,
    files,
    tabs,
    activePath,
    activeFile,
    tabFiles,
    selectedPath,
    loading,
    saving,
    previewError,
    conflict,
    conflictPaths,
    dirty,
    modified,
    cursor,
    load,
    select,
    openFile,
    closeTab,
    setContent,
    patchParam,
    save,
    fetchSharedImpact,
    resolveConflict,
    keepMine,
    dismissConflict,
    setPolicy,
    reload,
  }
}
