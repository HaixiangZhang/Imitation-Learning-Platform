<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ disabled: boolean; requireCheck?: boolean }>()
const emit = defineEmits<{ confirm: []; cancel: [] }>()
const checked = ref(false)
function reset() { checked.value = false }
watch(() => props.disabled, reset)
onMounted(() => document.addEventListener('visibilitychange', reset))
onBeforeUnmount(() => document.removeEventListener('visibilitychange', reset))
</script>

<template>
  <div class="return-confirm" role="group" aria-label="确认回零">
    <span>从臂将移动到六轴 0 rad，夹爪开度保持到失能。请确认回程无人、无障碍，失能后手臂和负载有支撑。</span>
    <label v-if="requireCheck" class="check-row">
      <input v-model="checked" type="checkbox" :disabled="disabled" />
      <span>已确认机械臂回零路径畅通、工作区无人，可执行回零。</span>
    </label>
    <div class="return-actions">
      <button type="button" class="btn ghost" :disabled="disabled" @click="emit('cancel')">
        {{ requireCheck ? '取消' : '取消，继续保持' }}
      </button>
      <button type="button" class="btn danger" :disabled="disabled || (requireCheck && !checked)"
        @click="emit('confirm')">{{ requireCheck ? '回零并失能' : '确认路径安全，开始回零' }}</button>
    </div>
  </div>
</template>

<style scoped>
.return-confirm { display: grid; gap: 10px; padding: 12px; border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--bone); font-size: 13px; line-height: 1.6; }
.return-actions { display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-end; }
</style>
