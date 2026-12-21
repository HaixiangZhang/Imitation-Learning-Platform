<script setup lang="ts">
import { useId } from 'vue'
import AppIcon from './AppIcon.vue'

defineProps<{ title: string; summary?: string }>()
const summaryId = useId()
const open = defineModel<boolean>('open', { default: true })
</script>

<template>
  <section class="panel fold-panel" :class="{ 'is-collapsed': !open }">
    <header class="panel-head">
      <button type="button" class="panel-title fold-toggle" :aria-expanded="open"
        :aria-describedby="!open && summary ? summaryId : undefined"
        :aria-label="(open ? '收起' : '展开') + title" @click="open = !open">
        <AppIcon name="chevron" /><span>{{ title }}</span>
        <span v-if="!open && summary" :id="summaryId" class="fold-summary" :title="summary">{{ summary }}</span>
      </button>
      <div v-if="$slots.actions" v-show="open" class="fold-actions"><slot name="actions" /></div>
    </header>
    <div v-show="open" class="fold-content"><slot /></div>
  </section>
</template>

<style scoped>
.fold-toggle, .fold-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.fold-toggle {
  background: transparent; border: 0; color: inherit; cursor: pointer;
  min-width: 0; max-width: 100%; flex-wrap: nowrap; white-space: nowrap;
  padding: 0 4px; min-height: 34px; font-family: inherit;
}
.fold-summary {
  min-width: 0; max-width: 10rem; overflow: hidden; text-overflow: ellipsis;
  color: var(--muted); font-size: 12px; font-weight: 400; font-variant-numeric: tabular-nums;
}
.fold-toggle:focus-visible { outline: 2px solid currentColor; outline-offset: 1px; }
.fold-panel > .panel-head { padding: 7px 14px; gap: 6px; }
.fold-panel.is-collapsed {
  width: fit-content !important; max-width: 100%; height: auto !important; min-width: 0; min-height: 0;
  align-self: start; justify-self: start; resize: none; overflow: hidden;
}
.is-collapsed > .panel-head { border: 0; padding: 1px 7px; }
.is-collapsed .fold-toggle .icon { transform: rotate(-90deg); }
</style>
