<script setup lang="ts">
import { useStudio } from '../stores/studio'
import { useToast } from '../composables/useToast'
import { errorMessage } from '../lib/format'

const studio = useStudio()
const toast = useToast()

async function change(event: Event) {
  const value = (event.target as HTMLSelectElement).value
  try {
    await studio.setPolicy(value)
  } catch (cause) {
    ;(event.target as HTMLSelectElement).value = studio.selectedPolicy
    toast.push('error', errorMessage(cause))
  }
}
</script>

<template>
  <label class="policy-select">
    <span class="policy-label">策略</span>
    <select :value="studio.selectedPolicy" :disabled="studio.loading" @change="change">
      <option value="">请选择策略</option>
      <option v-for="name in studio.policies" :key="name" :value="name">{{ name }}</option>
    </select>
  </label>
</template>

<style scoped>
.policy-select {
  display: flex;
  align-items: center;
  gap: 8px;
}

.policy-label {
  color: var(--muted);
  font-size: 13px;
}

.policy-select select {
  min-width: 120px;
  min-height: var(--control-height);
  padding: 6px 26px 6px 9px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-sm);
  background-color: var(--field);
  color: var(--ink);
  font-size: 13px;
  appearance: none;
  background-image: linear-gradient(45deg, transparent 50%, var(--muted) 50%),
    linear-gradient(135deg, var(--muted) 50%, transparent 50%);
  background-position: calc(100% - 13px) center, calc(100% - 9px) center;
  background-size: 4px 4px, 4px 4px;
  background-repeat: no-repeat;
}
</style>
