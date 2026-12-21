<script setup lang="ts">
import AppIcon from './AppIcon.vue'

defineProps<{ activeAction?: string }>()

const stages = [
  { key: 'record', label: '采集', to: '/record' },
  { key: 'inspect', label: '检查', to: '/inspect' },
  { key: 'train', label: '训练', to: '/train' },
  { key: 'inference', label: '推理', to: '/inference' },
  { key: 'evaluate', label: '评估', to: '/evaluate' },
]
</script>

<template>
  <section class="ribbon" aria-label="实验流程">
    <RouterLink
      v-for="(stage, index) in stages"
      :key="stage.key"
      :to="stage.to"
      class="ribbon-step"
      :class="{ active: activeAction === stage.key }"
    >
      <span class="ribbon-index">{{ String(index + 1).padStart(2, '0') }}</span>
      <span class="ribbon-label">{{ stage.label }}</span>
      <span v-if="index < stages.length - 1" class="ribbon-icon">
        <AppIcon name="arrow" />
      </span>
    </RouterLink>
  </section>
</template>

<style scoped>
.ribbon {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 4px;
  padding: 6px;
  background: var(--bone);
  border-radius: var(--radius);
}

.ribbon-step {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px;
  border-radius: var(--radius-sm);
  color: var(--ink);
  text-decoration: none;
}

.ribbon-step:hover { background: var(--paper); }
.ribbon-step.active { background: var(--clay-soft); color: var(--clay); }
.ribbon-index { color: var(--muted); font: 12px var(--font-mono); }
.ribbon-label { font-size: 14px; font-weight: 550; }
.ribbon-icon { margin-left: auto; color: var(--muted); }

@container main (max-width: 720px) {
  .ribbon-step { flex-direction: column; gap: 4px; padding: 8px 2px; }
  .ribbon-icon { display: none; }
}
</style>
