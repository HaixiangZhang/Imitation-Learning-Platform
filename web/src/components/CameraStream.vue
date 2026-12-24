<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import { api } from '../api/client'
import type { StreamCamera, StreamInfo } from '../api/types'
import { errorMessage } from '../lib/format'

const MAX_VIEWS = 3
const stateLabels: Record<string, string> = {
  idle: '未启动',
  streaming: '传输中',
  waiting: '等待推流',
  error: '异常',
}

const props = defineProps<{ resume?: boolean; excluded?: ReadonlySet<string>; paused?: boolean }>()
const emit = defineEmits<{ availability: [count: number]; preview: [name: string, enabled: boolean] }>()
let pendingResume = props.resume

const info = ref<StreamInfo | null>(null)
const live = reactive<Record<string, boolean>>({})
const sessions = reactive<Record<string, number>>({})
const message = ref('')
const visible = ref(!document.hidden)
let timer: number | undefined
let request = 0
let refreshing = false

const cameras = computed(() => info.value?.cameras ?? [])
const views = computed(() => cameras.value.slice(0, MAX_VIEWS))

function isLive(name: string) {
  return Boolean(live[name])
}

function srcFor(name: string) {
  return `/api/stream/${encodeURIComponent(name)}/mjpeg?session=${sessions[name] ?? 0}`
}

function ageText(item: StreamCamera) {
  const age = item.last_frame_age
  if (age == null) return '无帧'
  return age < 1 ? '刚刚' : `${age.toFixed(1)}s 前`
}

function schedule() {
  window.clearTimeout(timer)
  if (!visible.value || refreshing) return
  const busy = (pendingResume && views.value.length > 0) || info.value?.occupied ||
    views.value.some(camera => isLive(camera.name))
  timer = window.setTimeout(refresh, busy || !info.value ? 2000 : 15000)
}

async function refresh() {
  window.clearTimeout(timer)
  const version = ++request
  refreshing = true
  try {
    const next = await api.get<StreamInfo>('/stream')
    if (version !== request) return
    info.value = next
    message.value = next.remote.error || ''
    if (visible.value && pendingResume && !props.paused && next.enabled && !next.occupied && views.value.length) {
      pendingResume = false
      for (const camera of views.value) {
        if (!props.excluded?.has(camera.name) && !live[camera.name]) start(camera.name)
      }
    }
  } catch (cause) {
    if (version !== request) return
    message.value = errorMessage(cause)
    emit('availability', 0)
  } finally {
    if (version === request) {
      refreshing = false
      schedule()
    }
  }
}

function toggle(name: string) {
  emit('preview', name, !live[name])
  if (live[name]) live[name] = false
  else start(name)
}

function start(name: string) {
  message.value = ''
  sessions[name] = (sessions[name] ?? 0) + 1
  live[name] = true
}

function onError(name: string) {
  live[name] = false
  message.value = `无法打开 ${name}：相机可能被采集任务占用，或设备不存在。`
}

function onLoad() {
  message.value = ''
}

/** 停止所有预览：相机测试或开始采集前需要释放设备。 */
function stopAll() {
  pendingResume = false
  for (const name of Object.keys(live)) live[name] = false
}

watch(
  () => info.value,
  (value) => {
    if (value) emit('availability', value.cameras.length)
  },
  { immediate: true },
)

watch(live, schedule)

function visibilityChanged() {
  visible.value = !document.hidden
  if (visible.value) void refresh()
  else window.clearTimeout(timer)
}

onMounted(() => {
  document.addEventListener('visibilitychange', visibilityChanged)
  visibilityChanged()
})

onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', visibilityChanged)
  ++request
  window.clearTimeout(timer)
  stopAll()
})

defineExpose({ stopAll, refresh })
</script>

<template>
  <div class="stream">
    <div v-if="views.length" class="stream-grid">
      <div v-for="item in views" :key="item.name" class="stream-tile">
        <div class="stream-head">
          <span class="stream-name mono">{{ item.name }}</span>
          <button
            class="btn ghost"
            type="button"
            :disabled="paused || !info?.enabled || info?.occupied"
            @click="toggle(item.name)"
          >
            {{ isLive(item.name) ? '停止' : '预览' }}
          </button>
        </div>

        <div class="stream-frame">
          <img
            v-if="visible && !paused && isLive(item.name)"
            :key="sessions[item.name]"
            :src="srcFor(item.name)"
            :alt="item.name"
            @error="onError(item.name)"
            @load="onLoad"
          />
          <div v-else class="stream-placeholder">
            <span v-if="info?.occupied">相机正在被任务使用</span>
            <span v-else>{{ info?.enabled ? '预览已关闭' : '视频流已禁用' }}</span>
          </div>
        </div>

        <p v-if="item.state === 'error' && item.message" class="error-text stream-message">
          {{ item.message }}
        </p>
        <div class="stream-footer">
          <span>{{ stateLabels[item.state] ?? item.state }}</span>
          <span class="mono">{{ item.frames }} 帧</span>
          <span>{{ ageText(item) }}</span>
        </div>
      </div>
    </div>

    <p v-if="message" class="error-text stream-message">{{ message }}</p>
  </div>
</template>

<style scoped>
.stream {
  display: grid;
  gap: 10px;
}

.stream-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(200px, 100%), 1fr));
  gap: 12px;
}

.stream-tile {
  display: grid;
  gap: 7px;
  min-width: 0;
}

.stream-head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.stream-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  color: var(--muted);
  font-size: 11.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.stream-head .btn {
  flex: none;
  min-height: 26px;
  padding: 4px 9px;
  font-size: 11.5px;
}

.stream-frame {
  position: relative;
  aspect-ratio: 4 / 3;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: #101114;
}

.stream-frame img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}

.stream-placeholder {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  color: #adb4c0;
  font-size: 12px;
}

.stream-footer {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  color: var(--muted);
  font-size: 11px;
}

.stream-footer span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.stream-message {
  margin: 0;
}
</style>
