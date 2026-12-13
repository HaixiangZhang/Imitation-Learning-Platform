<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'

const props = defineProps<{
  text: string
  live?: boolean
  label?: string
}>()

const element = ref<HTMLElement>()
const stick = ref(true)

function onScroll() {
  const node = element.value
  if (!node) return
  stick.value = node.scrollHeight - node.scrollTop - node.clientHeight < 40
}

watch(
  () => props.text,
  async () => {
    await nextTick()
    if (stick.value && element.value) {
      element.value.scrollTop = element.value.scrollHeight
    }
  },
)
</script>

<template>
  <div class="log-panel">
    <div class="log-toolbar">
      <span>{{ label || 'console.log' }}</span>
      <span class="log-count">{{ text.length.toLocaleString() }} 字符</span>
      <span v-if="live" class="live"><i></i>实时输出</span>
      <span v-else>已结束</span>
    </div>
    <pre ref="element" @scroll="onScroll">{{ text || '等待进程输出…' }}</pre>
  </div>
</template>
