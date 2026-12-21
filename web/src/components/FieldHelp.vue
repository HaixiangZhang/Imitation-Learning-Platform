<script setup lang="ts">
import AppIcon from './AppIcon.vue'

defineProps<{ title: string }>()
</script>

<template>
  <details class="field-help">
    <summary><AppIcon name="chevron" :size="14" />{{ title }}</summary>
    <div><slot /></div>
  </details>
</template>

<style scoped>
.field-help { color: var(--ink-soft); font-size: 12px; line-height: 1.65; min-width: 0; }
summary { display: flex; align-items: center; gap: 5px; min-height: 28px; color: var(--clay); cursor: pointer; list-style: none; }
summary::-webkit-details-marker { display: none; }
details[open] .icon { transform: rotate(180deg); }
div { display: grid; gap: 8px; padding: 12px; background: var(--bone); border-radius: var(--radius-sm); overflow-wrap: anywhere; }
div :deep(code) { font: 12px/1.65 var(--font-mono); user-select: all; }
</style>
