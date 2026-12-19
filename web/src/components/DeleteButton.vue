<script setup lang="ts">
import AppIcon from './AppIcon.vue'

const props = defineProps<{ label: string; message: string; disabled?: boolean; showLabel?: boolean }>()
const emit = defineEmits<{ confirm: [] }>()

function ask() {
  if (!props.disabled && window.confirm(props.message)) emit('confirm')
}
</script>

<template>
  <button
    type="button" class="delete-action" :class="showLabel ? 'btn with-label' : 'icon-btn'" :aria-label="label" :title="label"
    :disabled="disabled" @mousedown.prevent @click.stop="ask"
  >
    <AppIcon name="cross" /><span v-if="showLabel">{{ label }}</span>
  </button>
</template>

<style scoped>
.delete-action { flex: none; width: 30px; height: 30px; padding: 0; color: var(--ink-soft); }
.delete-action.with-label { width: auto; min-height: 30px; padding: 5px 9px; gap: 4px; font-size: 11.5px; }
.delete-action:is(:hover, :focus-visible):enabled { background: var(--danger-soft); color: var(--danger); }
.delete-action:disabled { cursor: default; opacity: .4; }
</style>
