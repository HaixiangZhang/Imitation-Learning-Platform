<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'

import { bindCamera, scanCameras, testCamera, unbindCamera } from '../api/cameras'
import type { CameraBindResult, CameraScanEntry, CameraUnbindResult } from '../api/types/camera'
import { useToast } from '../composables/useToast'
import { errorMessage } from '../lib/format'
import AppIcon from './AppIcon.vue'

const props = defineProps<{ defaultFps?: number }>()
const emit = defineEmits<{
  (event: 'close'): void
  (event: 'bound', result: CameraBindResult): void
  (event: 'unbound', result: CameraUnbindResult): void
}>()

const toast = useToast()

const cameras = ref<CameraScanEntry[]>([])
const configured = ref<string[]>([])
const warning = ref('')
const selectedId = ref('')
const scanning = ref(false)
const scanError = ref('')
const testing = ref(false)
const testError = ref('')
const preview = ref<{ image: string; width: number; height: number; fps: number } | null>(null)
const testMessage = ref('')
const saving = ref(false)
const saveError = ref('')
const confirmingName = ref('')
const unbindingName = ref('')
const unbindError = ref('')
const unbindNotice = ref('')

/** `configured` 是 camera.devices 的键，对应列表里 `isConfigured(camera)` 标记的相机。 */
const boundNames = computed(() => configured.value)

const form = reactive({
  name: '',
  device: '',
  width: 640,
  height: 480,
  fps: props.defaultFps || 30,
})

function isConfigured(camera: CameraScanEntry) {
  if (camera.configured != null) return camera.configured
  return configured.value.includes(camera.device) || configured.value.includes(camera.id)
}

/** 用相机标签生成合法名称：去掉括号内的设备描述和路径字符。 */
/**
 * 用设备节点生成相机名：`/dev/video8` → `video8`。
 * 相机标签带分辨率和中文，用作 `observation.images.<name>` 会带空格和中文，
 * 容易让数据集 feature 名不可用，所以只取设备节点最后一段。
 */
function nameFromDevice(camera: CameraScanEntry) {
  const device = String(camera.device ?? '').trim()
  const base = device.split('/').filter(Boolean).pop() ?? ''
  const cleaned = base
    .replace(/[^\p{L}\p{N}._-]+/gu, '-')
    .replace(/^-+|-+$/g, '')
  if (cleaned && /^\d+$/.test(cleaned)) return `camera${cleaned}`
  if (cleaned) return cleaned
  return camera.index == null ? 'camera' : `camera${camera.index}`
}

async function runScan() {
  scanning.value = true
  scanError.value = ''
  preview.value = null
  testError.value = ''
  try {
    const result = await scanCameras()
    cameras.value = result.cameras ?? []
    configured.value = result.configured ?? []
    warning.value = result.warning ?? ''
  } catch (cause) {
    cameras.value = []
    configured.value = []
    warning.value = ''
    scanError.value = `扫描相机失败：${errorMessage(cause)}`
  } finally {
    scanning.value = false
  }
}

function selectCamera(camera: CameraScanEntry) {
  selectedId.value = camera.id
  form.name = nameFromDevice(camera)
  form.device = camera.device
  form.width = camera.width || 640
  form.height = camera.height || 480
  form.fps = camera.fps || props.defaultFps || 30
  preview.value = null
  testError.value = ''
  void runTest()
}

async function runTest() {
  const device = form.device.trim()
  if (!device) {
    testError.value = '请先选择相机或填写设备。'
    return
  }
  testing.value = true
  testError.value = ''
  testMessage.value = ''
  try {
    const result = await testCamera({
      device,
      width: Number(form.width) || undefined,
      height: Number(form.height) || undefined,
      fps: Number(form.fps) || undefined,
    })
    if (!result.ok || !result.image) {
      preview.value = null
      testError.value = result.message || '测试失败：未获取到画面，请确认相机未被占用。'
      return
    }
    preview.value = {
      image: result.image,
      width: result.width,
      height: result.height,
      fps: result.fps,
    }
    if (result.message) testMessage.value = result.message
  } catch (cause) {
    preview.value = null
    testError.value = `测试失败：${errorMessage(cause)}`
  } finally {
    testing.value = false
  }
}

async function save() {
  saveError.value = ''
  const name = form.name.trim()
  const device = form.device.trim()
  const width = Number(form.width)
  const height = Number(form.height)
  const fps = Number(form.fps)

  if (!name) {
    saveError.value = '请填写相机名称。'
    return
  }
  if (/[^\p{L}\p{N} ._-]/u.test(name)) {
    saveError.value = '相机名称只能包含字母、数字、空格、点、下划线和短横线。'
    return
  }
  if (!device) {
    saveError.value = '请选择相机设备。'
    return
  }
  if (!Number.isFinite(width) || width <= 0 || !Number.isFinite(height) || height <= 0) {
    saveError.value = '宽度和高度必须是正数。'
    return
  }
  if (!Number.isFinite(fps) || fps <= 0) {
    saveError.value = 'fps 必须是正数。'
    return
  }

  saving.value = true
  try {
    const result = await bindCamera({ name, device, width, height, fps })
    toast.push(
      'ok',
      result.restart_required
        ? '已保存，刷新页面或重启服务后主画面使用新绑定'
        : `已绑定相机 ${result.name}`,
    )
    emit('bound', result)
    emit('close')
  } catch (cause) {
    saveError.value = `保存失败：${errorMessage(cause)}`
  } finally {
    saving.value = false
  }
}

/** 清空其它提示并进入解绑二次确认，避免误删已绑定的相机。 */
function requestUnbind(name: string) {
  unbindError.value = ''
  unbindNotice.value = ''
  confirmingName.value = name
}

function cancelUnbind() {
  if (unbindingName.value) return
  confirmingName.value = ''
}

async function confirmUnbind() {
  const name = confirmingName.value
  if (!name) return
  unbindingName.value = name
  unbindError.value = ''
  unbindNotice.value = ''
  try {
    const result = await unbindCamera({ name })
    confirmingName.value = ''
    unbindNotice.value = result.restart_required
      ? `已解绑相机 ${result.name}，刷新页面或重启服务后生效`
      : `已解绑相机 ${result.name}`
    toast.push('ok', unbindNotice.value)
    emit('unbound', result)
    await runScan()
  } catch (cause) {
    unbindError.value = `解绑失败：${errorMessage(cause)}`
  } finally {
    unbindingName.value = ''
  }
}

function close() {
  if (saving.value || unbindingName.value) return
  emit('close')
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') close()
}

onMounted(() => {
  document.addEventListener('keydown', onKeydown)
  void runScan()
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <div class="modal" @click.self="close">
    <div class="modal-card camera-dialog" role="dialog" aria-modal="true" aria-label="测试与绑定相机">
      <header class="modal-head">
        <h2>测试与绑定相机</h2>
        <button class="modal-x" type="button" title="关闭" @click="close">×</button>
      </header>

      <div class="dialog-body">
        <div class="scan-bar">
          <span class="note">
            {{ scanning ? '正在扫描相机…' : `发现 ${cameras.length} 个相机` }}
          </span>
          <button class="btn ghost" type="button" :disabled="scanning" @click="runScan">
            <AppIcon name="refresh" />
            {{ scanning ? '扫描中…' : '重新扫描' }}
          </button>
        </div>

        <p v-if="scanError" class="error-text">{{ scanError }}</p>
        <p v-if="warning" class="note">{{ warning }}</p>

        <ul v-if="cameras.length" class="camera-list">
          <li v-for="camera in cameras" :key="camera.id">
            <button
              class="camera-item"
              type="button"
              :class="{ active: camera.id === selectedId }"
              @click="selectCamera(camera)"
            >
              <span class="camera-label">{{ camera.label }}</span>
              <span class="camera-meta mono">
                {{ camera.device }} · {{ camera.width }}×{{ camera.height }}@{{ camera.fps }}
              </span>
              <span v-if="isConfigured(camera)" class="tag" data-kind="shared">已绑定</span>
            </button>
          </li>
        </ul>
        <p v-else-if="!scanning && !scanError" class="note">
          未发现可用相机，请检查设备连接和当前用户对 /dev/video* 的权限。
        </p>

        <div class="preview">
          <img v-if="preview" :src="preview.image" alt="相机测试画面" />
          <div v-else class="preview-empty">
            <span>{{ testing ? '正在打开相机…' : '选择上方相机后自动测试并显示一帧画面' }}</span>
          </div>
        </div>
        <p v-if="testError" class="error-text">{{ testError }}</p>
        <p v-else-if="preview" class="note">
          测试画面 {{ preview.width }}×{{ preview.height }} @ {{ preview.fps }} fps
          <template v-if="testMessage"> · {{ testMessage }}</template>
        </p>

        <div class="camera-fields">
          <label class="field">
            <span class="field-label">相机名称</span>
            <input v-model="form.name" type="text" :disabled="saving" placeholder="例如：front" />
            <span class="field-hint">写入 camera.keys 的 observation.images.{{ form.name || '名称' }}</span>
          </label>
          <label class="field">
            <span class="field-label">宽度</span>
            <input v-model.number="form.width" type="number" min="1" :disabled="saving" />
          </label>
          <label class="field">
            <span class="field-label">高度</span>
            <input v-model.number="form.height" type="number" min="1" :disabled="saving" />
          </label>
          <label class="field">
            <span class="field-label">fps</span>
            <input v-model.number="form.fps" type="number" min="1" :disabled="saving" />
            <span class="field-hint">必须与 record.fps 一致，当前 {{ defaultFps || 30 }}。</span>
          </label>
          <label class="field wide">
            <span class="field-label">设备</span>
            <input v-model="form.device" type="text" :disabled="saving" placeholder="/dev/video0" />
          </label>
        </div>

        <div v-if="boundNames.length" class="bound-block">
          <span class="field-label">已绑定相机</span>
          <div v-for="name in boundNames" :key="name" class="bound-row">
            <span class="mono bound-name">{{ name }}</span>
            <template v-if="confirmingName === name">
              <span class="note bound-hint">解绑后需重新绑定才能采集。</span>
              <button
                class="btn danger"
                type="button"
                :disabled="Boolean(unbindingName)"
                @click="confirmUnbind"
              >
                {{ unbindingName === name ? '解绑中…' : '确认解绑' }}
              </button>
              <button
                class="btn ghost"
                type="button"
                :disabled="Boolean(unbindingName)"
                @click="cancelUnbind"
              >
                取消
              </button>
            </template>
            <button
              v-else
              class="btn ghost"
              type="button"
              :disabled="saving"
              @click="requestUnbind(name)"
            >
              取消绑定
            </button>
          </div>
          <p v-if="unbindError" class="error-text">{{ unbindError }}</p>
          <p v-else-if="unbindNotice" class="note">{{ unbindNotice }}</p>
        </div>

        <p v-if="saveError" class="error-text">{{ saveError }}</p>
        <p class="note">绑定会写入 configs/camera 组，已配置的相机不会被覆盖，请使用不同名称。</p>
      </div>

      <footer class="modal-actions">
        <button class="btn ghost" type="button" :disabled="saving" @click="close">取消</button>
        <button class="btn" type="button" :disabled="testing || saving" @click="runTest">
          {{ testing ? '测试中…' : '测试画面' }}
        </button>
        <button class="btn primary" type="button" :disabled="saving" @click="save">
          {{ saving ? '保存中…' : '绑定并保存' }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
.modal {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(30, 29, 26, 0.34);
  backdrop-filter: blur(2px);
}

.modal-card {
  display: flex;
  flex-direction: column;
  width: min(720px, 100%);
  max-height: 86vh;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--paper);
  box-shadow: var(--shadow);
}

.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 18px;
  border-bottom: 1px solid var(--line);
}

.modal-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 600;
}

.modal-x {
  padding: 0 4px;
  border: 0;
  background: transparent;
  color: var(--muted);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}

.dialog-body {
  display: grid;
  gap: 12px;
  padding: 14px 18px 18px;
  overflow: auto;
}

.scan-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.scan-bar .btn {
  min-height: 32px;
  padding: 6px 10px;
  font-size: 12px;
}

.camera-list {
  display: grid;
  gap: 6px;
  max-height: 208px;
  margin: 0;
  padding: 0;
  overflow: auto;
  list-style: none;
}

.camera-item {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 2px 10px;
  width: 100%;
  padding: 9px 11px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: white;
  text-align: left;
  cursor: pointer;
}

.camera-item:hover {
  border-color: var(--ink-soft);
}

.camera-item.active {
  border-color: var(--clay);
  box-shadow: inset 2px 0 var(--clay);
}

.camera-label {
  overflow: hidden;
  font-size: 12.5px;
  font-weight: 540;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.camera-meta {
  grid-column: 1;
  overflow: hidden;
  color: var(--muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.camera-item .tag {
  grid-column: 2;
  grid-row: 1;
  align-self: center;
}

.preview {
  position: relative;
  aspect-ratio: 16 / 9;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: #14130f;
}

.preview img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.preview-empty {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  padding: 0 18px;
  color: #9a9489;
  font-size: 12px;
  text-align: center;
}

.camera-fields {
  display: grid;
  grid-template-columns: minmax(0, 1fr) repeat(3, minmax(70px, 0.4fr));
  gap: 12px;
}

.camera-fields .field.wide {
  grid-column: 1 / -1;
}

.bound-block {
  display: grid;
  gap: 6px;
  padding-top: 10px;
  border-top: 1px dashed var(--line);
}

.bound-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 9px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--bone);
}

.bound-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bound-hint {
  flex: none;
  font-size: 11px;
}

.bound-row .btn {
  flex: none;
  min-height: 28px;
  padding: 5px 10px;
  font-size: 11.5px;
}

.modal-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding: 14px 18px;
  border-top: 1px solid var(--line);
}

@media (max-width: 640px) {
  .camera-fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
