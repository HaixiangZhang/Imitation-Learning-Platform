<script setup lang="ts">
import type { EditorFile } from '../composables/useConfigEditor'

withDefaults(
  defineProps<{
    files: EditorFile[]
    active: string
    dirty: Set<string>
    conflict?: Set<string>
  }>(),
  { conflict: () => new Set<string>() },
)

const emit = defineEmits<{
  select: [path: string]
  close: [path: string]
}>()
</script>

<template>
  <div class="file-tabs">
    <div
      v-for="file in files"
      :key="file.path"
      class="file-tab"
      :class="{ active: file.path === active }"
      @click="emit('select', file.path)"
    >
      <span class="file-name">{{ file.name }}</span>
      <span v-if="conflict.has(file.path)" class="file-conflict" title="磁盘内容已被修改"></span>
      <span v-if="dirty.has(file.path)" class="file-dirty" title="未保存"></span>
      <button
        class="file-close"
        type="button"
        title="关闭"
        @click.stop="emit('close', file.path)"
      >
        ×
      </button>
    </div>
    <span v-if="!files.length" class="file-empty">未打开文件</span>
  </div>
</template>

<style scoped>
.file-tabs {
  display: flex;
  align-items: center;
  gap: 2px;
  min-height: 38px;
  padding: 0 10px;
  overflow-x: auto;
  border-bottom: 1px solid var(--line);
}

.file-tab {
  display: flex;
  flex: none;
  align-items: center;
  gap: 6px;
  padding: 5px 6px 5px 9px;
  border: 1px solid transparent;
  border-radius: 6px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10.5px;
  white-space: nowrap;
  cursor: pointer;
}

.file-tab:hover {
  background: var(--bone);
  color: var(--ink-soft);
}

.file-tab.active {
  border-color: var(--line);
  background: var(--paper);
  color: var(--ink);
  box-shadow: inset 0 -2px var(--clay);
}

.file-dirty {
  width: 5px;
  height: 5px;
  border-radius: 999px;
  background: var(--clay);
}

.file-conflict {
  width: 5px;
  height: 5px;
  border-radius: 999px;
  background: var(--danger);
}

.file-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 15px;
  height: 15px;
  padding: 0;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--muted);
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
  opacity: 0;
}

.file-tab:hover .file-close,
.file-tab.active .file-close {
  opacity: 1;
}

.file-close:hover {
  background: var(--bone-deep);
  color: var(--ink);
}

.file-empty {
  color: var(--muted);
  font-size: 11px;
}
</style>
