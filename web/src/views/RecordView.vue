<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import { parametersFolded } from '../lib/layout'
import type { JobSummary } from '../api/types'
import RecordSession from '../components/RecordSession.vue'
import RecordPreview from '../components/RecordPreview.vue'
import { ApiError } from '../api/client'
import { deleteRecordHistory, loadRecordSettings, saveRecordSettings, type RecordSettings } from '../api/record'
import { preflightHardware } from '../api/cameras'
import type { HardwareCheck } from '../api/types/camera'
import CameraStream from '../components/CameraStream.vue'
import CameraTestDialog from '../components/CameraTestDialog.vue'
import ConfigForm from '../components/ConfigForm.vue'
import RecordHistoryInput from '../components/RecordHistoryInput.vue'
import FoldPanel from '../components/FoldPanel.vue'
import PageHeader from '../components/PageHeader.vue'
import SubNav from '../components/SubNav.vue'
import { subCollapsed, type SubNavItem } from '../lib/subnav'
import { useExperiment } from '../composables/useExperiment'
import { errorMessage } from '../lib/format'
import { fieldTag, getByPath, tagText, useConfigForm, type FieldSpec } from '../lib/config'

/** 常用参数：渲染在顶部操作区之后，顺序固定。 */
const primaryFields: FieldSpec[] = [
  { key: 'teleop.mode', label: '遥操作类型', type: 'select', wide: true },
  { key: 'task.instruction', label: '任务指令', wide: true, placeholder: '例如：把方块放进盒子' },
  {
    key: 'record.dataset_name', blank: true,
    label: '数据集文件名',
    placeholder: 'pick_place_v2',
    help: '填写后采集写入 data/recordings/<名称>；只允许字母、数字、点、下划线、短横线。',
  },
  { key: 'record.resume', label: '续录已有数据集', type: 'boolean', help: 'dataset.root 已存在时必须开启，否则拒绝覆盖。' },
  {
    key: 'dataset.root', blank: true,
    label: '本地路径',
    wide: true,
    placeholder: 'data/recordings/pick_place_v1',
    help: '与数据集文件名互斥，填写后按该路径写入；留空则由数据集文件名推导。',
  },
]

const timingFields: FieldSpec[] = [
  { key: 'record.fps', label: '采集频率', type: 'number', help: '必须与相机 fps 一致。' },
  { key: 'record.episodes', label: '轨迹数量', type: 'number' },
  { key: 'record.episode_time_s', label: '单条时长（秒）', type: 'number', help: '每条 episode 自动录制的时长。' },
  { key: 'record.reset_time_s', label: '恢复场景时长（秒）', type: 'number', help: '换场景或复位阶段的时长。' },
  { key: 'record.auto_inspect', label: '采集后自动划分数据集', type: 'boolean', help: '始终生成质量报告。开启后额外生成数据划分，质量不合格时标记失败。' },
]

const metadataFields: FieldSpec[] = [
  { key: 'record.operator', label: '操作者', placeholder: '例如：张三' },
  { key: 'record.scene', label: '场景', placeholder: '例如：桌面左侧光照' },
  { key: 'record.notes', label: '备注', wide: true, placeholder: '异常情况、物体位置等' },
]

// 新采集直接使用共享设备配置。旧版保存过的覆盖项仍可查看、修改并恢复。
const deviceFields: FieldSpec[] = [
  { key: 'robot.type', label: '机器人类型', placeholder: 'LeRobot 已注册类型' },
  { key: 'robot.plugin', label: '驱动包', placeholder: 'ilbench.hardware.dm_arm', help: '第三方设备通过 LeRobot 插件路径加载。' },
  {
    key: 'robot.args',
    label: '机器人参数',
    type: 'json',
    wide: true,
    help: '串口、速度缩放、夹爪零位等设备参数。',
  },
  {
    key: 'camera.keys',
    label: '相机数据键',
    type: 'json',
    wide: true,
    help: '需要与数据集 feature 一致，例如 observation.images.USB Camera。',
  },
  {
    key: 'camera.devices',
    label: '相机设备',
    type: 'json',
    wide: true,
    help: '相机名称、设备节点、分辨率和 fps；名称要和相机数据键去前缀后一致。',
  },
]

const fields = [...primaryFields, ...timingFields, ...metadataFields, ...deviceFields]

const { studio, busy, message, validate, launch } = useExperiment('record')
const { values, collect, reset } = useConfigForm(fields, computed(() => studio.config))
const confirmed = ref(false)
const stream = ref<InstanceType<typeof CameraStream> | null>(null)
const cameraTestOpen = ref(false)
const previewVersion = ref(0)
const stoppedCameras = new Set<string>()

function rememberPreview(name: string, enabled: boolean) {
  if (enabled) stoppedCameras.delete(name)
  else stoppedCameras.add(name)
}

const checking = ref(false)
const checks = ref<HardwareCheck[]>([])

const recordSummary = computed(() => {
  const fps = values['record.fps']
  const episodes = values['record.episodes']
  return [Number.isFinite(fps) && `${fps} FPS`, Number.isFinite(episodes) && `${episodes} 条`].filter(Boolean).join(' · ')
})
const datasetName = computed(() => String(values['record.dataset_name'] ?? '').trim())

const settings = ref<RecordSettings>()
const savedDevices = computed(() => deviceFields.filter(field => Object.hasOwn(settings.value?.values ?? {}, field.key)))
const loading = ref(true)
const saving = ref(false)
const session = ref<JobSummary>()
const closing = ref(false)
const recording = computed(() => session.value?.status === 'running')
const cameras = ref<string[]>([])
const folded = ref(parametersFolded.value)
function setParametersOpen(open: boolean) {
  folded.value = !open
  parametersFolded.value = folded.value
}
watch(parametersFolded, value => { folded.value = value })

function monitor(job: JobSummary) {
  if (session.value?.id === job.id) return
  session.value = job
  closing.value = false
  cameras.value = []
  folded.value = true
  confirmed.value = false
  cameraTestOpen.value = false
  message.value = ''
  checks.value = []
}

function finish(job: JobSummary) {
  if (job.id !== session.value?.id) return
  session.value = job
  previewVersion.value++
  if (job.status === 'failed') folded.value = true
  if (job.status === 'stopped') folded.value = false
  confirmed.value = false
  void studio.loadJobs()
}

watch(() => studio.running.find(job => job.action === 'record'), job => {
  if (job) monitor(job)
}, { immediate: true })

const locked = computed(() => recording.value || busy.value || checking.value || loading.value || saving.value || !studio.config.record)
const savedForm = ref('')
const dirty = computed(() => savedForm.value !== JSON.stringify(values))
const savedMessage = '采集参数已保存，仅用于数据采集。'
watch(dirty, changed => {
  if (changed && message.value === savedMessage) message.value = ''
})

// 表单以磁盘配置为基线，保存和启动都提交相对磁盘的完整差异。
watch([() => studio.config, settings], () => {
  reset()
  const overrides = settings.value?.values ?? {}
  for (const { key, type } of fields) {
    if (!Object.hasOwn(overrides, key)) continue
    const raw = overrides[key]
    values[key] = type === 'json' ? JSON.stringify(raw, null, 2) : raw ?? ''
  }
  savedForm.value = JSON.stringify(values)
}, { immediate: true })

onMounted(async () => {
  void studio.loadJobs()
  try {
    settings.value = await loadRecordSettings()
  } catch (cause) {
    message.value = `读取采集参数失败，当前使用共享配置，请刷新后再保存：${errorMessage(cause)}`
  } finally {
    loading.value = false
  }
})

async function removeHistory(field: string, option: string) {
  if (!settings.value || locked.value) return
  saving.value = true
  try {
    const next = await deleteRecordHistory(settings.value.revision, field, option)
    // 仅同步历史及被删除的值，不触发整张表单的重置。
    Object.assign(settings.value, next)
    const baseline = JSON.parse(savedForm.value)
    for (const form of [baseline, values]) {
      if (String(form[field] ?? '').trim() !== option) continue
      form[field] = ''
      if (field === 'record.dataset_name') form['record.resume'] = false
    }
    savedForm.value = JSON.stringify(baseline)
    message.value = '历史项已删除。'
  } catch (cause) {
    message.value = errorMessage(cause)
  } finally {
    saving.value = false
  }
}

function updateHistoryField(key: string, value: string) {
  values[key] = value
  if (key === 'record.dataset_name' && value.trim()) values['dataset.root'] = ''
}

function updateRoot(event: Event) {
  const root = (event.target as HTMLInputElement).value
  values['dataset.root'] = root
  if (root.trim()) values['record.dataset_name'] = ''
}

async function save() {
  if (!settings.value || locked.value) return
  saving.value = true
  try {
    settings.value = await saveRecordSettings(settings.value.revision, collectOverrides())
    message.value = savedMessage
  } catch (cause) {
    message.value = cause instanceof ApiError && cause.status === 409
      ? '采集参数已被其他页面修改，请保留当前输入，刷新后再保存。'
      : `保存失败：${errorMessage(cause)}`
  } finally {
    saving.value = false
  }
}

const cameraDevices = computed(() => {
  const devices = getByPath(studio.config, 'camera.devices')
  if (Array.isArray(devices)) return devices
  if (devices && typeof devices === 'object') return Object.keys(devices)
  return []
})

const defaultCameraFps = computed(() => {
  const fps = Number(getByPath(studio.config, 'record.fps'))
  return Number.isFinite(fps) && fps > 0 ? fps : 30
})

function collectOverrides(): Record<string, unknown> {
  const overrides = collect()
  for (const field of deviceFields) {
    if (!savedDevices.value.includes(field)) delete overrides[field.key]
  }
  // 通用表单会把空字符串转换为 null，保留采集备注等字段原本的字符串类型。
  for (const key of ['record.operator', 'record.scene', 'record.notes']) {
    if (overrides[key] === null) {
      if (getByPath(studio.config, key) === '') delete overrides[key]
      else overrides[key] = ''
    }
  }
  if (!String(values['task.instruction'] ?? '').trim()) throw new Error('请填写任务指令')
  return overrides
}

async function check() {
  try {
    await validate(collectOverrides())
  } catch (cause) {
    message.value = errorMessage(cause)
  }
}

async function start() {
  if (!confirmed.value) {
    message.value = '请先确认现场安全。'
    return
  }

  let overrides: Record<string, unknown>
  try {
    overrides = collectOverrides()
  } catch (cause) {
    message.value = errorMessage(cause)
    return
  }

  checking.value = true
  message.value = ''
  checks.value = []
  try {
    const result = await preflightHardware(overrides)
    checks.value = result.checks ?? []
    if (!result.ok) {
      const failed = checks.value.filter((item) => !item.ok)
      message.value = failed.length
        ? `硬件预检未通过：${failed.map((item) => item.message || item.name).join('；')}`
        : '硬件预检未通过，请检查串口和相机配置。'
      return
    }
  } catch (cause) {
    message.value = `硬件预检请求失败：${errorMessage(cause)}`
    return
  } finally {
    checking.value = false
  }

  stream.value?.stopAll()
  const job = await launch(overrides, { confirm: true })
  if (job) monitor(job)
  else previewVersion.value++
}

/** 测试前先停止所有 MJPEG 预览，避免测试相机被占用。 */
function openCameraTest() {
  stream.value?.stopAll()
  cameraTestOpen.value = true
}

async function onCameraChanged() {
  // 绑定操作已写入共享配置，只更新相机字段，保留其余未保存的编辑。
  const draft = { ...values }
  loading.value = true
  try {
    await stream.value?.refresh()
    await studio.loadConfig()
    Object.assign(values, draft)
    for (const key of ['camera.devices', 'camera.keys']) {
      values[key] = JSON.stringify(getByPath(studio.config, key), null, 2)
    }
  } catch (cause) {
    message.value = `相机已更新，但刷新配置失败：${errorMessage(cause)}`
  } finally {
    loading.value = false
  }
}

const recordItems = computed(() => {
  const items: SubNavItem[] = [
    { title: '采集参数', summary: '遥操作、任务与数据集', group: '参数', icon: 'config', target: '.record-layout .primary-grid' },
    { title: '采集时序', summary: recordSummary.value || '频率、轨迹与时长', group: '参数', icon: 'jobs', target: '.record-timing' },
    { title: '采集备注', summary: '操作者与场景', group: '参数', icon: 'copy', target: '.record-notes' },
  ]
  if (savedDevices.value.length) {
    items.push({ title: '设备覆盖项', summary: '已保存的设备设置', group: '参数', icon: 'monitor', target: '.record-devices' })
  }
  if (!recording.value) {
    items.push({ title: '开始采集', summary: '前往安全确认与预检', group: '功能', icon: 'record', target: '.record-layout .top-actions' })
  }
  if (session.value && session.value.status !== 'stopped') {
    items.push({ title: '采集终端', summary: recording.value ? '进度与停止' : '查看日志', group: '功能', icon: 'terminal', target: '[data-layout-id="record-terminal"]' })
  }
  items.push({ title: '相机画面', summary: recording.value ? '采集进程预览' : '实时预览与相机测试', group: '功能', icon: 'monitor', target: '.record-layout .wide-aside' })
  return items
})
const section = ref('采集参数')
watch(section, value => {
  if (!subCollapsed.value && value !== '开始采集') confirmed.value = false
})
const showPreview = computed(() => subCollapsed.value || section.value === '相机画面' || recording.value)
watch(() => session.value?.status, status => {
  if (status === 'running' || status === 'failed' || status === 'completed') section.value = '采集终端'
  else if (status === 'stopped') section.value = '采集参数'
}, { immediate: true })
</script>

<template>
  <SubNav v-model:section="section" :items="recordItems" />
  <PageHeader
    title="数据采集"
    description="连接真实机械臂和遥操作设备，采集带任务指令的演示数据。"
  >
    <template #actions>
      <RouterLink to="/inspect" class="btn ghost">导入已有数据集</RouterLink>
    </template>
  </PageHeader>

  <div class="wide-layout record-layout">
    <div class="record-main" :class="{ failed: session?.status === 'failed' }">
    <FoldPanel v-show="subCollapsed || !['相机画面', '采集终端'].includes(section)" v-panel-size data-layout-id="record-parameters" class="parameters" :title="subCollapsed ? '采集参数' : section === '开始采集' ? '采集确认' : section"
      :summary="recording || loading ? '' : recordSummary" :open="!folded" @update:open="setParametersOpen">
      <template #actions>
        <span v-if="!recording && (loading || dirty)" class="tag" data-kind="shared">{{ loading ? '正在读取…' : '有未保存的修改' }}</span>
      </template>
      <div class="panel-body">
        <div v-if="!recording" class="top-actions">
          <p v-if="!subCollapsed && section === '开始采集'" class="note">{{ recordSummary }} · {{ values['task.instruction'] }}</p>
          <p v-if="session?.status === 'stopped'" class="note" role="status">
            采集已停止，请现场确认从臂失能状态。
            <RouterLink :to="{ path: '/jobs', query: { id: session.id } }">查看运行记录</RouterLink>
          </p>
          <div v-show="subCollapsed || section === '开始采集'" class="safety-line">
            <label class="check-row">
              <input v-model="confirmed" type="checkbox" :disabled="locked" />
              <span>我已确认急停可用、工作区无人，并准备好随时停止采集。</span>
            </label>
          </div>

          <ul v-if="checks.length" class="preflight-list">
            <li v-for="item in checks" :key="item.name" :data-ok="item.ok">
              <b>{{ item.name }}</b>
              <span>{{ item.message }}</span>
            </li>
          </ul>

          <div class="form-actions">
            <span class="form-message" role="status">{{ message }}</span>
            <button class="btn" type="button" :disabled="locked || !settings" @click="save">
              {{ saving ? '保存中…' : '保存参数' }}
            </button>
            <button class="btn" type="button" :disabled="locked" @click="check">校验配置</button>
            <button
              v-show="subCollapsed || section === '开始采集'" class="btn primary"
              type="button"
              :disabled="locked || !confirmed"
              @click="start"
            >
              {{ checking ? '正在预检…' : busy ? '正在提交…' : '开始采集' }}
            </button>
          </div>
        </div>

        <p v-if="!getByPath(studio.config, 'robot.type')" class="error-text robot-warning">
          请先在配置中心设置已注册的 LeRobot 机器人类型。
        </p>

        <div v-show="subCollapsed || section === '采集参数'" class="form-grid primary-grid">
          <div
            v-for="field in primaryFields"
            :key="field.key"
            class="field"
            :class="{ wide: field.wide }"
          >
            <label class="field-label" :for="field.key">
              {{ field.label }}
              <span class="tag" :data-kind="fieldTag(field.key)">{{ tagText(field.key) }}</span>
            </label>

            <span v-if="field.type === 'boolean'" class="check-row">
              <input :id="field.key" v-model="values[field.key]" type="checkbox" :disabled="locked" />
              <span>{{ values[field.key] ? '已开启' : '已关闭' }}</span>
            </span>
            <template v-else-if="field.key === 'teleop.mode'">
              <select :id="field.key" v-model="values[field.key]" :disabled="locked">
                <option value="leader">主臂遥操作</option>
                <option value="hybrid">自定义（主臂 + 键盘夹爪）</option>
                <option value="keyboard">键盘遥操作</option>
              </select>
              <span v-if="values[field.key] === 'hybrid'" class="field-hint">
                采集开始后，点击下方键盘控制区，按 O 张开夹爪，按 C 闭合。
              </span>
              <span v-else-if="values[field.key] === 'keyboard'" class="field-hint">
                采集开始后，点击下方键盘控制区，用键盘控制机械臂。
              </span>
            </template>
            <RecordHistoryInput
              v-else-if="field.key === 'task.instruction' || field.key === 'record.dataset_name'"
              :id="field.key"
              :model-value="values[field.key]"
              :label="field.label"
              :placeholder="field.placeholder"
              :options="(field.key === 'task.instruction' ? settings?.history.instructions : settings?.history.dataset_names) ?? []"
              :disabled="locked"
              @remove="removeHistory(field.key, $event)"
              @update:model-value="updateHistoryField(field.key, $event)"
            />
            <input
              v-else
              :id="field.key"
              :value="values[field.key]"
              @input="updateRoot"
              type="text"
              :placeholder="field.placeholder"
              :disabled="locked"
            />

            <span v-if="field.help" class="field-hint">{{ field.help }}</span>
            <span v-if="field.key === 'record.dataset_name' && datasetName" class="field-hint derived-path">
              将写入 <code>data/recordings/{{ datasetName }}</code>
            </span>
          </div>
        </div>

        <ConfigForm v-show="subCollapsed || section === '采集时序'" class="record-timing" :fields="timingFields" :values="values" :disabled="locked" />
        <details v-show="subCollapsed || section === '采集备注'" class="optional-fields record-notes">
          <summary>采集备注（选填）</summary>
          <ConfigForm :fields="metadataFields" :values="values" :disabled="locked" />
        </details>
        <details v-if="savedDevices.length" v-show="subCollapsed || section === '设备覆盖项'" class="optional-fields record-devices" open>
          <summary>已保存的设备覆盖项</summary>
          <ConfigForm :fields="savedDevices" :values="values" :disabled="locked" />
        </details>
      </div>
    </FoldPanel>

    <RecordSession v-show="subCollapsed || recording || section === '采集终端'"
      v-if="session && session.status !== 'stopped'" :key="session.id" :job="session"
      @closing="closing = true" @end="finish" @cameras="cameras = $event"
    />
    </div>

    <div v-show="showPreview" class="wide-aside">
      <p v-if="recording && closing" class="note">等待采集进程释放相机后恢复预览。</p>
      <RecordPreview v-else-if="session && recording" :id="session.id" :cameras="cameras" />
      <section v-else v-panel-size data-layout-id="record-preview" class="panel">
        <header class="panel-head">
          <span class="panel-title">实时画面</span>
          <div class="panel-tools">
            <span class="tag" data-kind="shared">MJPEG</span>
            <button class="btn ghost camera-test" type="button" :disabled="locked" @click="openCameraTest">
              测试相机
            </button>
          </div>
        </header>
        <div class="panel-body">
          <CameraStream
            :key="previewVersion" ref="stream" :resume="previewVersion > 0"
            :excluded="stoppedCameras" :paused="!showPreview || busy || checking || cameraTestOpen"
            @preview="rememberPreview"
          />
          <p v-if="!cameraDevices.length" class="note stream-note">
            尚未配置相机。点击「测试相机」扫描设备并在弹窗中绑定，绑定结果会写入
            configs/camera 组。
          </p>
          <p class="note stream-note">采集时显示录制画面，结束后自动恢复预览。手动关闭的相机保持关闭。</p>
        </div>
      </section>
    </div>
  </div>

  <CameraTestDialog
    v-if="cameraTestOpen"
    :default-fps="defaultCameraFps"
    @close="cameraTestOpen = false"
    @bound="onCameraChanged"
    @unbound="onCameraChanged"
  />
</template>

<style scoped>
.record-main { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; min-width: 0; }
.record-main.failed > .parameters { order: 1; }
.parameters:not(.is-collapsed) { container: parameters / inline-size; }
.parameters :deep(.field) { grid-template-columns: minmax(0, 1fr); overflow-wrap: anywhere; }
.parameters :deep(.field-label) { flex-wrap: wrap; }
.parameters :deep(input), .parameters :deep(select), .parameters :deep(textarea) { min-width: 0; }
.parameters :deep(.check-row input) { min-height: 0; flex: none; }
.form-message { flex: 1 0 100%; overflow-wrap: anywhere; }
.form-message:empty { display: none; }
.form-actions .btn { flex: 1 1 auto; padding-inline: 10px; }
.wide-aside { overflow-wrap: anywhere; }
@container parameters (max-width: 540px) {
  .parameters :deep(.form-grid) { grid-template-columns: minmax(0, 1fr); }
  .panel-body { padding: 15px; }
}
@container parameters (max-width: 315px) {
  .form-actions .primary { flex-basis: 100%; }
}
@media (min-width: 1081px) {
  .record-layout:has(.parameters.is-collapsed):not(:has(.record-main > :nth-child(2))) { grid-template-columns: max-content minmax(0, 1fr); }
  .record-layout { grid-template-columns: minmax(0, 0.85fr) minmax(0, 1fr); }
}

.top-actions {
  margin-bottom: 18px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
}

.top-actions .safety-line {
  margin-top: 0;
}

.top-actions .form-actions {
  flex-wrap: wrap;
  margin-top: 14px;
  padding-top: 0;
  border-top: 0;
}

.optional-fields { margin-top: 16px; border-top: 1px solid var(--line); }
.optional-fields summary { cursor: pointer; padding-top: 14px; font-size: 13px; color: var(--ink-soft); }
.optional-fields[open] summary { margin-bottom: 14px; }
.primary-grid {
  margin-bottom: 22px;
  padding-bottom: 20px;
  border-bottom: 1px solid var(--line);
}

.derived-path code {
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--bone);
  font-family: var(--font-mono);
}

.robot-warning {
  margin-bottom: 16px;
  padding: 9px 11px;
  border: 1px solid var(--danger-line);
  border-radius: 7px;
  background: var(--danger-soft);
}

.stream-note {
  margin-top: 10px;
}

.panel-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.camera-test {
  min-height: 28px;
  padding: 5px 9px;
  border-color: var(--line);
  font-size: 11.5px;
}

.preflight-list {
  display: grid;
  gap: 6px;
  margin: 16px 0 0;
  padding: 0;
  list-style: none;
  font-size: 12px;
  line-height: 1.5;
}

.preflight-list li {
  display: grid;
  gap: 2px;
  padding: 7px 10px;
  border: 1px solid var(--line);
  border-left: 2px solid var(--danger);
  border-radius: var(--radius-sm);
  background: var(--bone);
  color: var(--ink-soft);
}

.preflight-list li[data-ok='true'] {
  border-left-color: var(--sage);
}

.preflight-list b {
  color: var(--ink);
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 540;
}
</style>
