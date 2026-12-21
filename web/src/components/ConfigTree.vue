<script setup lang="ts">
import { computed, reactive, watch } from 'vue'

import AppIcon from './AppIcon.vue'
import type { ConfigParam } from '../api/types/config'
import { emptyFilter, filterActive, filterParams, type FieldTag, type ParamFilter } from '../lib/config'

interface TreeRow {
  key: string
  path: string
  depth: number
  param?: ConfigParam
  children: TreeRow[]
  leaves: number
  changed: boolean
}

const props = withDefaults(
  defineProps<{
    params: ConfigParam[]
    policy: string
    variants: Record<string, Record<string, unknown>>
    selected: string
    changed?: Set<string>
  }>(),
  { changed: () => new Set<string>() },
)

const emit = defineEmits<{
  select: [param: ConfigParam]
  variant: [policy: string, path: string]
  update: [param: ConfigParam, value: string]
}>()

const collapsed = reactive(new Set<string>())
const filter = reactive<ParamFilter>(emptyFilter())

const variantGroups = computed(() => {
  const groups = new Map<string, string[]>()
  for (const path of Object.keys(props.variants)) {
    const key = path.split('.')[0]
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(path)
  }
  return groups
})
const tags: { value: 'all' | FieldTag; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'policy', label: '策略' },
  { value: 'tune', label: '调优' },
  { value: 'shared', label: '共享' },
]

const fileOptions = computed(() => [...new Set(props.params.map((param) => param.file))].sort())
const filtering = computed(() => filterActive(filter))
const visible = computed(() => filterParams(props.params, filter, props.changed))
const changedCount = computed(() => props.changed.size)

const tree = computed<TreeRow[]>(() => {
  const roots: TreeRow[] = []
  const index = new Map<string, TreeRow>()
  for (const param of visible.value) {
    const parts = param.path.split('.')
    let parent: TreeRow | undefined
    let acc = ''
    for (let depth = 0; depth < parts.length; depth += 1) {
      acc = acc ? `${acc}.${parts[depth]}` : parts[depth]
      let row = index.get(acc)
      if (!row) {
        row = { key: parts[depth], path: acc, depth, children: [], leaves: 0, changed: false }
        index.set(acc, row)
        if (parent) parent.children.push(row)
        else roots.push(row)
      }
      if (depth === parts.length - 1) row.param = param
      if (props.changed.has(param.path)) row.changed = true
      parent = row
    }
  }
  const count = (row: TreeRow): number => {
    row.leaves = row.children.length ? 0 : 1
    for (const child of row.children) {
      row.leaves += count(child)
      if (child.changed) row.changed = true
    }
    return row.leaves
  }
  roots.forEach(count)
  return roots
})

const rows = computed(() => {
  const flat: TreeRow[] = []
  const walk = (items: TreeRow[]) => {
    for (const row of items) {
      flat.push(row)
      if (row.children.length && !collapsed.has(row.path)) walk(row.children)
    }
  }
  walk(tree.value)
  return flat
})

const containerPaths = computed(() => {
  const paths: string[] = []
  const walk = (items: TreeRow[]) => {
    for (const row of items) {
      if (row.children.length) {
        paths.push(row.path)
        walk(row.children)
      }
    }
  }
  walk(tree.value)
  return paths
})

const allCollapsed = computed(
  () => containerPaths.value.length > 0 && containerPaths.value.every((path) => collapsed.has(path)),
)

collapseAll()
watch(filter, () => {
  collapsed.clear()
  if (!filtering.value) collapseAll()
})
watch(() => props.selected, path => {
  const parts = path.split('.')
  for (let i = 1; i < parts.length; i++) collapsed.delete(parts.slice(0, i).join('.'))
}, { immediate: true })

function toggle(path: string) {
  if (collapsed.has(path)) collapsed.delete(path)
  else collapsed.add(path)
}

function collapseAll() {
  for (const path of containerPaths.value) collapsed.add(path)
}

function expandAll() {
  collapsed.clear()
}

function resetFilter() {
  Object.assign(filter, emptyFilter())
}

function choose(row: TreeRow) {
  if (row.param) emit('select', row.param)
}

function display(value: unknown): string {
  if (value === null || value === undefined) return 'null'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function textValue(param: ConfigParam): string {
  if (param.value === null || param.value === undefined) return ''
  return String(param.value)
}
</script>

<template>
  <div class="config-tree">
    <div class="tree-tools">
      <div class="tree-search">
        <input
          v-model="filter.text"
          class="tree-input search"
          type="search"
          placeholder="搜索参数路径、文件名或值"
          spellcheck="false"
        />
        <button
          v-if="filtering"
          class="tool-link"
          type="button"
          title="清除筛选"
          @click="resetFilter"
        >
          重置
        </button>
      </div>
      <div class="tree-filters">
        <select v-model="filter.tag" class="tree-input compact" title="按 tag 过滤">
          <option v-for="tag in tags" :key="tag.value" :value="tag.value">{{ tag.label }}</option>
        </select>
        <select v-model="filter.file" class="tree-input compact" title="按文件过滤">
          <option value="">全部文件</option>
          <option v-for="file in fileOptions" :key="file" :value="file">{{ file }}</option>
        </select>
        <button
          class="tool-chip"
          type="button"
          :class="{ active: filter.onlyChanged }"
          :disabled="!changedCount"
          :title="changedCount ? '只看已修改的参数' : '没有已修改的参数'"
          @click="filter.onlyChanged = !filter.onlyChanged"
        >
          已修改 {{ changedCount }}
        </button>
        <button
          class="icon-btn fold-toggle"
          type="button"
          :aria-expanded="!allCollapsed"
          :aria-label="allCollapsed ? '展开全部节点' : '折叠全部节点'"
          :title="allCollapsed ? '展开全部节点' : '折叠全部节点'"
          @click="allCollapsed ? expandAll() : collapseAll()"
        >
          <AppIcon name="chevron" />
        </button>
      </div>
      <p v-if="filtering" class="tree-summary">
        匹配 {{ visible.length }} / {{ params.length }} 项
      </p>
    </div>

    <details v-if="variantGroups.size && !filtering" class="variants">
      <summary>策略差异 · {{ Object.keys(variants).length }}</summary>
      <p>仅列出值不同或仅部分策略具有的参数。点击对应值打开该策略的 YAML。</p>
      <details v-for="[group, paths] in variantGroups" :key="group">
        <summary>{{ group }} · {{ paths.length }}</summary>
        <div v-for="path in paths" :key="path" class="variant-row">
          <code>{{ path }}</code>
          <button v-for="(value, name) in variants[path]" :key="name" type="button"
            :class="{ current: name === policy }" @click="emit('variant', String(name), path)">
            {{ name }} · {{ display(value) }}
          </button>
        </div>
      </details>
    </details>

    <template v-for="row in rows" :key="row.path">
      <div
        v-if="row.children.length"
        class="tree-row"
        :class="{ selected: row.param?.path === selected, changed: row.changed }"
        :style="{ paddingLeft: 8 + row.depth * 12 + 'px' }"
      >
        <button class="tree-key tree-toggle" type="button" :aria-expanded="!collapsed.has(row.path)" @click="toggle(row.path)">
          <AppIcon name="chevron" :size="14" />{{ row.key }}
        </button>
        <span v-if="collapsed.has(row.path)" class="tree-count">{{ row.leaves }}</span>
        <span v-if="row.depth === 0 && variantGroups.has(row.key)" class="tree-tag">{{ policy }}</span>
      </div>

      <div
        v-else
        class="tree-leaf"
        :class="{ selected: row.param?.path === selected, locked: row.param?.protected }"
        :style="{ paddingLeft: 8 + row.depth * 12 + 'px' }"
      >
        <div class="tree-leaf-head">
          <button class="tree-key" type="button" :title="row.param?.path" @click="choose(row)">
            {{ row.key }}
          </button>
          <span v-if="row.changed" class="tree-changed" title="本次已修改"></span>
          <span v-if="variants[row.path]" class="tree-tag"
            :title="row.param?.used_by.join(' / ')">{{ policy }}</span>
          <span v-if="row.param?.protected" class="tree-lock">锁定</span>
        </div>

        <template v-if="row.param">
          <select
            v-if="row.param.kind === 'boolean' && row.param.editable"
            class="tree-input"
            :value="textValue(row.param)"
            @change="emit('update', row.param, ($event.target as HTMLSelectElement).value)"
          >
            <option value="true">true</option>
            <option value="false">false</option>
          </select>
          <input
            v-else-if="row.param.editable && row.param.kind !== 'map' && row.param.kind !== 'list'"
            class="tree-input"
            :type="row.param.kind === 'number' ? 'number' : 'text'"
            step="any"
            :value="textValue(row.param)"
            :placeholder="row.param.kind === 'null' ? 'null' : ''"
            @change="emit('update', row.param, ($event.target as HTMLInputElement).value)"
          />
          <span v-else class="tree-readonly">
            {{ row.param.kind === 'map' ? '{ }' : row.param.kind === 'list' ? '[ ]' : display(row.param.value) }}
          </span>
        </template>
      </div>
    </template>

    <div v-if="!rows.length" class="tree-empty">
      {{ filtering ? '没有匹配的参数，试试放宽筛选条件' : '暂无参数' }}
    </div>
  </div>
</template>

<style scoped>
.config-tree {
  display: grid;
  align-content: start;
  gap: 1px;
}

.tree-tools {
  display: grid;
  gap: 6px;
  padding: 2px 4px 8px;
  border-bottom: 1px dashed var(--line);
  margin-bottom: 6px;
}

.tree-search {
  display: flex;
  align-items: center;
  gap: 6px;
}

.tree-search .search {
  flex: 1;
  min-height: 28px;
}

.tree-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}

.tree-input.compact {
  width: auto;
  max-width: 118px;
  min-height: 24px;
  padding: 2px 5px;
  font-size: 10.5px;
}

.tool-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 24px;
  padding: 2px 7px;
  border: 1px solid var(--line);
  border-radius: 5px;
  background: var(--paper);
  color: var(--ink-soft);
  font-size: 10.5px;
  cursor: pointer;
}

.tool-chip:hover {
  border-color: var(--line-strong);
}

.tool-chip.active {
  border-color: var(--clay);
  background: var(--clay-soft);
  color: var(--clay);
}

.tool-chip:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.tool-link {
  flex: none;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--clay);
  font-size: 10.5px;
  cursor: pointer;
}

.tree-summary {
  color: var(--muted);
  font-size: 10px;
}

.tree-row,
.tree-leaf-head {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.tree-row {
  padding: 3px 8px 3px 0;
  border-radius: 6px;
}

.tree-row:hover {
  background: color-mix(in srgb, var(--ink) 3%, transparent);
}

.tree-row.selected {
  background: var(--clay-soft);
}

.tree-row.changed > .tree-key {
  color: var(--clay);
}

.tree-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 24px;
}
.tree-toggle .icon { color: var(--muted); flex: none; }
.tree-toggle[aria-expanded="false"] .icon { transform: rotate(-90deg); }

.tree-key {
  overflow: hidden;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ink);
  font-family: var(--font-mono);
  font-size: 11.5px;
  font-weight: 550;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
}

.tree-row .tree-key {
  font-family: var(--font-body);
  font-size: 12.5px;
}

.tree-key:hover {
  color: var(--clay);
}

.tree-count {
  color: var(--muted);
  font-size: 10px;
}

.variants { margin: 0 0 6px; padding: 0 8px; font-size: 12px; }
.variants summary { padding: 6px 0; color: var(--clay); cursor: pointer; }
.variants p { color: var(--muted); font-size: 11px; line-height: 1.6; }
.variant-row { display: flex; flex-wrap: wrap; gap: 4px; padding: 6px 0; overflow-wrap: anywhere; }
.variant-row code { flex-basis: 100%; font-size: 11px; }
.variant-row button {
  max-width: 100%; padding: 3px 6px; border: none; border-radius: 5px;
  background: var(--bone); color: var(--ink-soft); font-size: 11px;
  overflow-wrap: anywhere; cursor: pointer; text-align: left;
}
.tree-tag { margin-left: auto; padding: 2px 6px; border-radius: 5px; font-size: 10px; }
.tree-tag, .variant-row button.current, .variant-row button:hover {
  background: var(--clay-soft);
  color: var(--clay);
}

.tree-leaf {
  display: grid;
  gap: 4px;
  padding: 4px 8px 6px 0;
  border-radius: 6px;
}

.tree-leaf:hover {
  background: color-mix(in srgb, var(--ink) 2.5%, transparent);
}

.tree-leaf.selected {
  background: var(--clay-soft);
}

.tree-leaf.locked .tree-key {
  color: var(--muted);
}

.tree-changed {
  flex: none;
  width: 5px;
  height: 5px;
  border-radius: 999px;
  background: var(--clay);
}

.tree-lock {
  color: var(--muted);
  font-size: 9px;
}

.tree-input {
  width: 100%;
  min-height: 26px;
  padding: 3px 7px;
  border: 1px solid var(--line);
  border-radius: 5px;
  background: var(--paper);
  color: var(--ink);
  font-family: var(--font-mono);
  font-size: 11px;
}

.tree-input:focus {
  border-color: var(--clay);
  outline: none;
  box-shadow: 0 0 0 2px var(--clay-soft);
}

.tree-readonly {
  overflow: hidden;
  padding: 3px 7px;
  color: var(--ink-soft);
  font-family: var(--font-mono);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tree-empty {
  padding: 14px 8px;
  color: var(--muted);
  font-size: 11px;
  line-height: 1.5;
  text-align: center;
}
</style>
