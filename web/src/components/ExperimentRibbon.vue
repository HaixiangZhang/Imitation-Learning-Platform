<script setup lang="ts">
import type { JobSummary } from '../api/types'
import AppIcon from './AppIcon.vue'

defineProps<{ jobs: JobSummary[]; activeAction?: string }>()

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
      <span class="ribbon-icon">
        <AppIcon name="arrow" />
      </span>
    </RouterLink>
  </section>
</template>

<style scoped>
.ribbon {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--paper);
}

.ribbon-step {
  position: relative;
  display: grid;
  gap: 3px;
  padding: 16px 18px 15px;
  border-left: 1px solid var(--line);
  color: var(--ink);
  text-decoration: none;
  transition: background 160ms ease;
}

.ribbon-step:first-child {
  border-left: 0;
}

.ribbon-step:hover {
  background: var(--bone);
}

.ribbon-step.active {
  background: var(--bone);
  box-shadow: inset 0 2px 0 var(--clay);
}

.ribbon-index {
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 10px;
}

.ribbon-label {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 520;
  line-height: 1.2;
}

.ribbon-icon {
  position: absolute;
  top: 15px;
  right: 14px;
  color: var(--muted);
  opacity: 0.42;
}

.ribbon-icon .icon {
  width: 13px;
  height: 13px;
}

@media (max-width: 860px) {
  .ribbon {
    grid-template-columns: repeat(5, minmax(136px, 1fr));
    overflow-x: auto;
  }
}
</style>
