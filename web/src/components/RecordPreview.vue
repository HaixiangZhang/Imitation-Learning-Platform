<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const props = defineProps<{ id: string; cameras: string[] }>()
const frames = ref<Record<string, string>>({})
const failed = ref<Record<string, boolean>>({})
const cameraKey = computed(() => JSON.stringify([props.id, ...props.cameras]))

// 只读取采集进程已经发布的图像。每路至多一个请求，掉线时清除旧帧。
watch(cameraKey, (_, __, onCleanup) => {
  const timers = new Set<number>()
  const controller = new AbortController()
  const signal = controller.signal
  frames.value = {}
  failed.value = {}

  async function reload(camera: string) {
    const url = `/api/jobs/${encodeURIComponent(props.id)}/frame?camera=${encodeURIComponent(camera)}`
    try {
      const response = await fetch(url, { cache: 'no-store', signal: AbortSignal.any([signal, AbortSignal.timeout(3000)]) })
      if (!response.ok || !response.headers.get('Content-Type')?.startsWith('image/jpeg')) throw new Error()
      const blob = await response.blob()
      if (signal.aborted) return
      if (frames.value[camera]) URL.revokeObjectURL(frames.value[camera])
      frames.value[camera] = URL.createObjectURL(blob)
      failed.value[camera] = false
    } catch {
      if (signal.aborted) return
      if (frames.value[camera]) URL.revokeObjectURL(frames.value[camera])
      delete frames.value[camera]
      failed.value[camera] = true
    }
    const timer = window.setTimeout(() => {
      timers.delete(timer)
      void reload(camera)
    }, failed.value[camera] ? 1000 : 200)
    timers.add(timer)
  }

  for (const camera of props.cameras) void reload(camera)
  onCleanup(() => {
    controller.abort()
    for (const timer of timers) window.clearTimeout(timer)
    for (const src of Object.values(frames.value)) URL.revokeObjectURL(src)
  })
}, { immediate: true })
</script>

<template>
  <section v-panel-size data-layout-id="record-frames" class="panel">
    <header class="panel-head">
      <span class="panel-title">采集画面</span>
      <span class="tag" data-kind="shared">录制进程</span>
    </header>
    <div class="panel-body">
      <p v-if="!cameras.length" class="note">暂无采集画面，等待录制进程提供相机帧。</p>
      <figure v-for="camera in cameras" :key="camera">
        <figcaption>{{ camera }}</figcaption>
        <p v-if="failed[camera]" class="note">暂时无法获取录制帧，正在重试。不会重新打开相机。</p>
        <img v-else-if="frames[camera]" :src="frames[camera]" :alt="camera + ' 采集画面'" @error="failed[camera] = true" />
        <p v-else class="note">等待第一帧…</p>
      </figure>
    </div>
  </section>
</template>

<style scoped>
figure { margin: 0; }
figure + figure { margin-top: 14px; }
figcaption { margin-bottom: 8px; font: 12px var(--font-mono); overflow-wrap: anywhere; }
img { width: 100%; display: block; border-radius: var(--radius-sm); }
</style>
