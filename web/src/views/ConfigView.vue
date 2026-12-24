<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'

import type { ConfigImpact, ConfigParam } from '../api/types/config'
import AppIcon from '../components/AppIcon.vue'
import ConfigTree from '../components/ConfigTree.vue'
import FileTabs from '../components/FileTabs.vue'
import SubNav from '../components/SubNav.vue'
import { subCollapsed } from '../lib/subnav'
import PageHeader from '../components/PageHeader.vue'
import { useConfigEditor } from '../composables/useConfigEditor'
import { diffLines } from '../lib/config'

const {
  policy,
  policies,
  policyErrors,
  variants,
  params,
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
} = useConfigEditor()

// 并行读取工作区与编辑器，参数树不必等待 CodeMirror 下载及解析。
type Editor = typeof import('../components/YamlEditor.vue')['default']
const YamlEditor = shallowRef<Editor>()
const yaml = ref<InstanceType<Editor>>()
const editorFailed = ref(false)

async function loadEditor() {
  try {
    YamlEditor.value = (await import('../components/YamlEditor.vue')).default
  } catch {
    editorFailed.value = true
  }
}

watch(yaml, (editor) => {
  const param = params.value.find(item => item.path === selectedPath.value)
  if (editor && param?.file === activePath.value) editor.revealLine(param.line)
}, { flush: 'post' })

const dirtySet = computed(() => new Set(dirty.value.map((file) => file.path)))

const impacts = ref<ConfigImpact[]>([])
const impactOpen = ref(false)
const diffOpen = ref(false)
const diffIndex = ref(0)

const conflictOpen = computed(() => Boolean(conflict.value))
const diffFile = computed(() => conflict.value?.files[diffIndex.value])
const diffRows = computed(() =>
  diffFile.value ? diffLines(diffFile.value.mine, diffFile.value.theirs) : [],
)
const diffStats = computed(() => {
  let added = 0
  let removed = 0
  for (const row of diffRows.value) {
    if (row.kind === 'add') added += 1
    else if (row.kind === 'remove') removed += 1
  }
  return { added, removed }
})

async function choose(param: ConfigParam) {
  select(param)
  await nextTick()
  yaml.value?.revealLine(param.line)
}

function update(param: ConfigParam, value: string) {
  patchParam(param, value)
}

function onCursor(line: number, column: number) {
  cursor.line = line
  cursor.column = column
}

async function onPolicy(event: Event) {
  const target = event.target as HTMLSelectElement
  await setPolicy(target.value)
  target.value = policy.value
}

async function openVariant(target: string, path: string) {
  if (loading.value || saving.value) return
  await setPolicy(target)
  if (policy.value !== target) return
  const param = params.value.find(item => item.path === path)
  if (param) await choose(param)
}

async function requestSave() {
  if (saving.value || loading.value || !dirty.value.length) return
  impacts.value = await fetchSharedImpact()
  if (impacts.value.length) {
    impactOpen.value = true
    return
  }
  await save()
}

async function confirmSave() {
  impactOpen.value = false
  await save()
}

function cancelSave() {
  impactOpen.value = false
  impacts.value = []
}

function openDiff() {
  diffIndex.value = 0
  diffOpen.value = true
}

async function conflictReload() {
  diffOpen.value = false
  await resolveConflict()
}

async function conflictKeepMine() {
  diffOpen.value = false
  await keepMine()
}

function closeConflict() {
  diffOpen.value = false
  dismissConflict()
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    if (diffOpen.value) diffOpen.value = false
    else if (impactOpen.value) cancelSave()
    return
  }
  if (!(event.ctrlKey || event.metaKey) || event.altKey) return
  if (event.key.toLowerCase() !== 's') return
  event.preventDefault()
  void requestSave()
}

function onBeforeUnload(event: BeforeUnloadEvent) {
  if (!dirty.value.length) return
  event.preventDefault()
  event.returnValue = ''
}

watch(conflict, (value) => {
  if (value) return
  diffOpen.value = false
  diffIndex.value = 0
})

onBeforeRouteLeave(() =>
  dirty.value.length
    ? window.confirm('有未保存的配置修改，离开后这些修改会丢失。确定离开？')
    : true,
)

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('beforeunload', onBeforeUnload)
  load()
  void loadEditor()
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('beforeunload', onBeforeUnload)
})
</script>

<template>
  <SubNav :width="360" :items="[
    { title: '参数树', summary: '筛选与策略差异', group: '参数', icon: 'config', target: '.tree-panel' },
    { title: 'YAML 编辑器', summary: dirty.length ? dirty.length + ' 个文件未保存' : '编辑与预览', group: '功能', icon: 'terminal', target: '.editor-panel' },
  ]" />
  <PageHeader
    title="配置中心"
    description="展开参数组或对比策略差异。保存前自动备份原文件。"
  >
    <template #actions>
      <label class="policy-pick">
        <span>策略</span>
        <select :value="policy" :disabled="loading || saving" @change="onPolicy">
          <option disabled value="">请选择策略</option>
          <option v-for="name in policies" :key="name" :value="name">{{ name }}</option>
        </select>
      </label>
      <button class="btn ghost" type="button" :disabled="loading || saving" @click="reload">
        <AppIcon name="refresh" class="icon" />
        重新加载
      </button>
      <button
        class="btn primary"
        type="button"
        title="保存全部（Ctrl+S）"
        :disabled="!dirty.length || saving"
        @click="requestSave"
      >
        {{ saving ? '保存中…' : dirty.length ? `保存全部 · ${dirty.length}` : '保存全部' }}
      </button>
    </template>
  </PageHeader>

  <details v-if="Object.keys(policyErrors).length" class="policy-warning">
    <summary>部分策略无法加载，影响范围可能不完整（{{ Object.keys(policyErrors).join('、') }}）</summary>
    <p v-for="(message, name) in policyErrors" :key="name">{{ name }} · {{ message }}</p>
  </details>
  <div class="config-layout" :class="{ docked: !subCollapsed }">
    <Teleport defer to="#subnav-body" :disabled="subCollapsed">
      <section v-panel-size data-layout-id="tree" class="panel tree-panel">
        <header class="panel-head">
          <span class="panel-title">参数</span>
          <span class="tree-meta">
            {{ params.length }} 项<template v-if="modified.size"> · 已改 {{ modified.size }}</template>
          </span>
        </header>
        <div class="tree-body">
          <ConfigTree
            v-if="params.length"
            :key="policy"
            :params="params"
            :policy="policy"
            :variants="variants"
            @variant="openVariant"
            :selected="selectedPath"
            :changed="modified"
            @select="choose"
            @update="update"
          />
          <div v-else class="empty">
            <strong>暂无参数</strong>
            <span>{{ loading ? '正在读取配置…' : '检查 configs/ 是否完整' }}</span>
          </div>
        </div>
      </section>
    </Teleport>

    <section v-panel-size data-layout-id="editor" class="panel editor-panel">
      <FileTabs
        :files="tabFiles"
        :active="activePath"
        :dirty="dirtySet"
        :conflict="conflictPaths"
        @select="openFile"
        @close="closeTab"
      />
      <div class="editor-body">
        <YamlEditor
          v-if="activeFile && YamlEditor"
          ref="yaml"
          :model-value="activeFile.content"
          :path="activeFile.path"
          @update:model-value="setContent(activeFile.path, $event)"
          @cursor="onCursor"
        />
        <div v-else-if="activeFile" class="empty" role="status">
          <span v-if="editorFailed">编辑器加载失败。请保存参数修改后刷新页面。</span>
          <span v-else>正在加载 YAML 编辑器…</span>
        </div>
        <div v-else class="empty">
          <strong>未打开文件</strong>
          <span>从左侧点击任意参数定位源码</span>
        </div>
      </div>
      <footer class="editor-status">
        <span class="status-path">{{ activeFile?.name || '—' }}</span>
        <span class="status-cursor">行 {{ cursor.line }} · 列 {{ cursor.column }}</span>
        <span v-if="dirty.length" class="status-dirty">{{ dirty.length }} 个文件未保存</span>
        <span v-if="previewError" class="status-error" :title="previewError">{{ previewError }}</span>
        <span v-else class="status-ok">{{ dirty.length ? '预览有效' : '已同步' }}</span>
        <span class="status-hint">Ctrl+S 保存</span>
      </footer>
    </section>
  </div>

  <div v-if="impactOpen" class="modal" @click.self="cancelSave">
    <div class="modal-card" role="dialog" aria-modal="true">
      <header class="modal-head">
        <h2>共享文件影响确认</h2>
        <button class="modal-x" type="button" title="关闭" @click="cancelSave">×</button>
      </header>
      <p class="modal-note">
        下列文件被多个策略共用，保存后会同时改变这些策略的配置。确认影响范围后再继续。
      </p>
      <ul class="impact-list">
        <li v-for="item in impacts" :key="item.path">
          <code class="impact-path">{{ item.path }}</code>
          <span class="impact-meta">{{ item.policies.length }} 个策略引用</span>
          <div class="chips">
            <span v-for="name in item.policies" :key="name" class="chip">{{ name }}</span>
          </div>
        </li>
      </ul>
      <footer class="modal-actions">
        <button class="btn ghost" type="button" @click="cancelSave">取消</button>
        <button class="btn primary" type="button" :disabled="saving" @click="confirmSave">
          {{ saving ? '保存中…' : '确认保存' }}
        </button>
      </footer>
    </div>
  </div>

  <div v-if="conflictOpen && !diffOpen" class="modal" @click.self="closeConflict">
    <div class="modal-card" role="dialog" aria-modal="true">
      <header class="modal-head">
        <h2>保存冲突</h2>
        <button class="modal-x" type="button" title="关闭" @click="closeConflict">×</button>
      </header>
      <p class="modal-note">
        {{ conflict?.message }}。磁盘上的内容已经变化，请选择处理方式；本地修改仍然保留在编辑器中。
      </p>
      <ul class="conflict-list">
        <li v-for="(file, index) in conflict?.files ?? []" :key="file.path">
          <code class="impact-path">{{ file.path }}</code>
          <button class="tool-link" type="button" @click="diffIndex = index; diffOpen = true">
            查看差异
          </button>
        </li>
      </ul>
      <footer class="modal-actions">
        <button class="btn ghost" type="button" @click="openDiff">查看差异</button>
        <button class="btn" type="button" @click="conflictReload">重新加载</button>
        <button class="btn danger" type="button" :disabled="saving" @click="conflictKeepMine">
          保留我的修改
        </button>
      </footer>
    </div>
  </div>

  <div v-if="diffOpen && diffFile" class="modal" @click.self="diffOpen = false">
    <div class="modal-card wide" role="dialog" aria-modal="true">
      <header class="modal-head">
        <h2>冲突差异 · {{ diffFile.name }}</h2>
        <button class="modal-x" type="button" title="关闭" @click="diffOpen = false">×</button>
      </header>
      <div v-if="(conflict?.files.length ?? 0) > 1" class="diff-tabs">
        <button
          v-for="(file, index) in conflict?.files ?? []"
          :key="file.path"
          class="tool-chip"
          type="button"
          :class="{ active: index === diffIndex }"
          @click="diffIndex = index"
        >
          {{ file.name }}
        </button>
      </div>
      <p class="modal-note">
        行首 <code>+</code> 为本地修改新增、<code>−</code> 为本地修改相对磁盘删除的行，其余为两侧一致的内容。新增
        {{ diffStats.added }} 行，删除 {{ diffStats.removed }} 行。
      </p>
      <div class="diff-body">
        <div v-for="(row, index) in diffRows" :key="index" class="diff-row" :data-kind="row.kind">
          <span class="diff-no">{{ row.mineLine ?? '' }}</span>
          <span class="diff-no">{{ row.theirsLine ?? '' }}</span>
          <span class="diff-sign">{{ row.kind === 'add' ? '+' : row.kind === 'remove' ? '−' : ' ' }}</span>
          <span class="diff-text">{{ row.kind === 'remove' ? row.mine : row.theirs }}</span>
        </div>
      </div>
      <footer class="modal-actions">
        <button class="btn ghost" type="button" @click="diffOpen = false">返回</button>
        <button class="btn" type="button" @click="conflictReload">重新加载</button>
        <button class="btn danger" type="button" :disabled="saving" @click="conflictKeepMine">
          保留我的修改
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.config-layout {
  display: grid;
  grid-template-columns: 340px minmax(0, 1fr);
  gap: 18px;
  height: clamp(520px, calc(100vh - 250px), 920px);
}

.tree-panel,
.editor-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.tree-meta {
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10.5px;
}

.tree-body {
  flex: 1;
  min-height: 0;
  padding: 8px 6px 12px;
  overflow: auto;
}

.editor-body {
  flex: 1;
  min-height: 0;
  background: var(--paper);
}

.editor-status {
  display: flex;
  align-items: center;
  gap: 14px;
  min-height: 34px;
  padding: 0 14px;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 11px;
}

.status-path {
  overflow: hidden;
  max-width: 42%;
  font-family: var(--font-mono);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.status-cursor,
.status-dirty {
  flex: none;
}

.policy-warning {
  margin-bottom: 12px;
  color: var(--danger);
  overflow-wrap: anywhere;
}

.status-error {
  overflow: hidden;
  margin-left: auto;
  max-width: 46%;
  color: var(--danger);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.status-ok {
  flex: none;
  margin-left: auto;
  color: var(--sage);
}

.status-hint {
  flex: none;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10px;
}

.policy-pick {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--muted);
  font-size: 11.5px;
}

.policy-pick select {
  min-width: 100px;
  padding: 6px 26px 6px 9px;
  border: 1px solid var(--line-strong);
  border-radius: 7px;
  background-color: var(--paper);
  color: var(--ink);
  font-size: 12px;
  appearance: none;
  background-image: linear-gradient(45deg, transparent 50%, var(--muted) 50%),
    linear-gradient(135deg, var(--muted) 50%, transparent 50%);
  background-position: calc(100% - 13px) 13px, calc(100% - 9px) 13px;
  background-size: 4px 4px, 4px 4px;
  background-repeat: no-repeat;
}

.policy-pick select:disabled {
  opacity: 0.5;
}

/* 弹窗 */

.modal {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: color-mix(in srgb, var(--ink) 34%, transparent);
  backdrop-filter: blur(2px);
}

.modal-card {
  display: flex;
  flex-direction: column;
  width: min(560px, 100%);
  max-height: 82vh;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--paper);
  box-shadow: var(--shadow);
}

.modal-card.wide {
  width: min(920px, 100%);
}

.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 18px;
  border-bottom: 1px solid var(--line);
}

.modal-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 600;
}

.modal-x {
  padding: 0 4px;
  border: 0;
  background: transparent;
  color: var(--muted);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}

.modal-note {
  padding: 12px 18px 0;
  color: var(--ink-soft);
  font-size: 12px;
  line-height: 1.6;
}

.modal-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding: 14px 18px;
  border-top: 1px solid var(--line);
}

.impact-list,
.conflict-list {
  display: grid;
  gap: 10px;
  margin: 12px 0 16px;
  padding: 0 18px;
  overflow: auto;
  list-style: none;
}

.impact-list li,
.conflict-list li {
  display: grid;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--bone);
}

.conflict-list li {
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
}

.impact-path {
  overflow: hidden;
  font-family: var(--font-mono);
  font-size: 11.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.impact-meta {
  color: var(--muted);
  font-size: 10.5px;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.chip {
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--clay-soft);
  color: var(--clay);
  font-family: var(--font-mono);
  font-size: 10px;
}

.tool-chip {
  display: inline-flex;
  align-items: center;
  min-height: 24px;
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: 5px;
  background: var(--paper);
  color: var(--ink-soft);
  font-size: 10.5px;
  cursor: pointer;
}

.tool-chip.active {
  border-color: var(--clay);
  background: var(--clay-soft);
  color: var(--clay);
}

.tool-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--clay);
  font-size: 11px;
  cursor: pointer;
}

.diff-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  padding: 12px 18px 0;
}

.diff-body {
  flex: 1;
  min-height: 0;
  margin: 12px 18px 16px;
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--bone);
  font-family: var(--font-mono);
  font-size: 11px;
  line-height: 1.65;
}

.diff-row {
  display: grid;
  grid-template-columns: 40px 40px 16px minmax(0, 1fr);
  gap: 6px;
  padding: 0 8px;
  white-space: pre;
}

.diff-row[data-kind='add'] {
  background: var(--sage-soft);
}

.diff-row[data-kind='remove'] {
  background: var(--danger-soft);
  color: var(--danger);
}

.diff-no {
  color: var(--muted);
  text-align: right;
  user-select: none;
}

.diff-sign {
  color: var(--muted);
  text-align: center;
}

.diff-text {
  overflow: hidden;
  text-overflow: ellipsis;
}

@media (max-width: 1080px) {
  .config-layout {
    grid-template-columns: 1fr;
    height: auto;
  }

  .tree-panel {
    max-height: 360px;
  }

  .editor-panel {
    height: 560px;
  }
}

.config-layout.docked {
  grid-template-columns: minmax(0, 1fr) !important;
}

.config-layout.docked > :deep(.column-grip) {
  display: none;
}

#subnav-body .tree-panel {
  min-height: 360px;
  max-width: 100%;
  max-height: none;
  resize: none;
}
</style>
