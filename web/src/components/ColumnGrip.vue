<script setup lang="ts">
import { dragWidth } from '../composables/usePanelResize'

defineProps<{ label: string; width: () => number; resize: (width: number) => void }>()
defineEmits<{ reset: [] }>()
</script>

<template>
  <div class="column-grip resize-grip" role="separator" aria-orientation="vertical" :aria-label="label"
    title="拖动或按左右键调整栏宽，双击恢复布局" tabindex="0"
    @pointerdown="dragWidth($event, width(), resize)"
    @keydown.left.prevent="resize(width() - 16)"
    @keydown.right.prevent="resize(width() + 16)"
    @keydown.home.prevent="$emit('reset')" @dblclick="$emit('reset')" />
</template>
