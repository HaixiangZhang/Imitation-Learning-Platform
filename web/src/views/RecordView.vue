<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import { preflightHardware } from '../api/cameras'
import type { HardwareCheck } from '../api/types/camera'
import CameraStream from '../components/CameraStream.vue'
import CameraTestDialog from '../components/CameraTestDialog.vue'
import ConfigForm from '../components/ConfigForm.vue'
import PageHeader from '../components/PageHeader.vue'
import { useExperiment } from '../composables/useExperiment'
import { errorMessage, formatValue } from '../lib/format'
import { fieldTag, getByPath, tagText, useConfigForm, type FieldSpec } from '../lib/config'

/** 常用参数：渲染在顶部操作区之后，顺序固定。 */
const primaryFields: FieldSpec[] = [
  { key: 'task.instruction', label: '任务指令', wide: true, placeholder: '例如：把方块放进盒子' },
  {
    key: 'record.dataset_name',
    label: '数据集文件名',
    placeholder: 'pick_place_v2',
    help: '填写后采集写入 data/recordings/<名称>；只允许字母、数字、点、下划线、短横线。',
  },
  { key: 'record.resume', label: '续录已有数据集', type: 'boolean', help: 'dataset.root 已存在时必须开启，否则拒绝覆盖。' },
  {
    key: 'dataset.root',
    label: '本地路径',
    wide: true,
    placeholder: 'data/recordings/pick_place_v1',
    help: '与数据集文件名互斥，填写后按该路径写入；留空则由数据集文件名推导。',
  },
]

const restFields: FieldSpec[] = [
  { key: 'robot.type', label: '机器人类型', placeholder: 'LeRobot 已注册类型' },
  { key: 'robot.plugin', label: '驱动包', placeholder: 'ilbench.hardware.dm_arm', help: '第三方设备通过 LeRobot 插件路径加载。' },
  { key: 'teleoperator.type', label: '遥操作类型', placeholder: 'LeRobot 已注册类型' },
  { key: 'record.fps', label: '采集频率', type: 'number', help: '必须与相机 fps 一致。' },
  { key: 'record.episodes', label: '轨迹数量', type: 'number' },
  { key: 'record.episode_time_s', label: '单条时长（秒）', type: 'number', help: '每条 episode 自动录制的时长。' },
  { key: 'record.reset_time_s', label: '复位时长（秒）', type: 'number', help: '换场景或复位阶段的时长。' },
  { key: 'record.auto_inspect', label: '采集后自动检查', type: 'boolean', help: '生成 quality.json、split.json 和 manifest.json。' },
  { key: 'record.operator', label: '操作者', placeholder: '例如：张三' },
  { key: 'record.scene', label: '场景', placeholder: '例如：桌面左侧光照' },
  { key: 'record.notes', label: '备注', wide: true, placeholder: '异常情况、物体位置等' },
  {
    key: 'robot.args',
    label: '机器人参数',
    type: 'json',
    wide: true,
    help: '串口、速度缩放、夹爪零位等设备参数。',
  },
  { key: 'teleoperator.args', label: '遥操作参数', type: 'json', wide: true },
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

const fields = [...primaryFields, ...restFields]

const { studio, busy, message, validate, launch } = useExperiment('record')
const { values, collect } = useConfigForm(fields, computed(() => studio.config))
const confirmed = ref(false)
const stream = ref<InstanceType<typeof CameraStream> | null>(null)
const cameraTestOpen = ref(false)
const checking = ref(false)
const checks = ref<HardwareCheck[]>([])

const datasetName = computed(() => String(values['record.dataset_name'] ?? '').trim())

// 数据集文件名与 dataset.root 互斥：填了名称就清空路径，避免后端校验直接失败。
watch(
  () => values['record.dataset_name'],
  (value) => {
    if (String(value ?? '').trim()) values['dataset.root'] = ''
  },
)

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

/** 空的数据集文件名不下发覆盖，只在真正填写时传给后端。 */
function collectOverrides(): Record<string, unknown> {
  const overrides = collect()
  if (overrides['record.dataset_name'] === null) delete overrides['record.dataset_name']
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

  await launch(overrides, { confirm: true })
}

/** 测试前先停止所有 MJPEG 预览，避免测试相机被占用。 */
function openCameraTest() {
  stream.value?.stopAll()
  cameraTestOpen.value = true
}

async function onCameraBound() {
  try {
    await stream.value?.refresh()
    await studio.loadConfig()
  } catch (cause) {
    message.value = `相机已保存，但刷新配置失败：${errorMessage(cause)}`
  }
}

async function onCameraUnbound() {
  try {
    await stream.value?.refresh()
    await studio.loadConfig()
  } catch (cause) {
    message.value = `相机已解绑，但刷新配置失败：${errorMessage(cause)}`
  }
}
</script>

<template>
  <PageHeader
    title="数据采集"
    description="连接真实机械臂和遥操作设备，采集带任务指令的演示数据。"
  >
    <template #actions>
      <RouterLink to="/inspect" class="btn ghost">导入已有数据集</RouterLink>
    </template>
  </PageHeader>

  <div class="wide-layout">
    <section class="panel">
      <header class="panel-head">
        <span class="panel-title">采集参数</span>
        <span class="tag" data-kind="shared">共用配置</span>
      </header>
      <div class="panel-body">
        <div class="top-actions">
          <div class="safety-line">
            <label class="check-row">
              <input v-model="confirmed" type="checkbox" />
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
            <span class="form-message">{{ message }}</span>
            <button class="btn" type="button" :disabled="busy || checking" @click="check">校验配置</button>
            <button
              class="btn primary"
              type="button"
              :disabled="busy || checking || !confirmed"
              @click="start"
            >
              {{ checking ? '正在预检…' : busy ? '正在提交…' : '开始采集' }}
            </button>
          </div>
        </div>

        <p v-if="!getByPath(studio.config, 'robot.type')" class="error-text robot-warning">
          robot.type 尚未配置。请先填写已注册的 LeRobot 机器人类型。
        </p>

        <div class="form-grid primary-grid">
          <label
            v-for="field in primaryFields"
            :key="field.key"
            class="field"
            :class="{ wide: field.wide }"
          >
            <span class="field-label">
              {{ field.label }}
              <span class="tag" :data-kind="fieldTag(field.key)">{{ tagText(field.key) }}</span>
            </span>

            <span v-if="field.type === 'boolean'" class="check-row">
              <input v-model="values[field.key]" type="checkbox" :disabled="busy" />
              <span>{{ values[field.key] ? '已开启' : '已关闭' }}</span>
            </span>
            <input
              v-else
              v-model="values[field.key]"
              type="text"
              :placeholder="field.placeholder"
              :disabled="busy"
            />

            <span v-if="field.help" class="field-hint">{{ field.help }}</span>
            <span v-if="field.key === 'record.dataset_name' && datasetName" class="field-hint derived-path">
              将写入 <code>data/recordings/{{ datasetName }}</code>
            </span>
          </label>
        </div>

        <ConfigForm :fields="restFields" :values="values" :disabled="busy" />
      </div>
    </section>

    <div class="wide-aside">
      <section class="panel">
        <header class="panel-head">
          <span class="panel-title">实时画面</span>
          <div class="panel-tools">
            <span class="tag" data-kind="shared">MJPEG</span>
            <button class="btn ghost camera-test" type="button" @click="openCameraTest">
              测试相机
            </button>
          </div>
        </header>
        <div class="panel-body">
          <CameraStream ref="stream" />
          <p v-if="!cameraDevices.length" class="note stream-note">
            尚未配置相机。点击「测试相机」扫描设备并在弹窗中绑定，绑定结果会写入
            configs/camera 组。
          </p>
          <p class="note stream-note">采集运行时会自动释放相机，请先停止预览再开始采集。</p>
        </div>
      </section>

      <div class="aside-grid">
        <section class="panel">
          <header class="panel-head"><span class="panel-title">数据集</span></header>
          <div class="panel-body">
            <div class="summary-list">
              <div>
                <span>repo_id</span>
                <b class="mono">{{ formatValue(getByPath(studio.config, 'dataset.repo_id')) }}</b>
              </div>
              <div>
                <span>root</span>
                <b class="mono">{{ formatValue(getByPath(studio.config, 'dataset.root')) }}</b>
              </div>
              <div>
                <span>任务</span>
                <b>{{ formatValue(getByPath(studio.config, 'task.instruction')) }}</b>
              </div>
            </div>
          </div>
        </section>

        <section class="panel">
          <header class="panel-head"><span class="panel-title">现场检查</span></header>
          <div class="panel-body">
            <ul class="check-list">
              <li>采集会连接真实机械臂并执行遥操作动作。</li>
              <li>确认急停可用、工作区无人、速度限制已设置。</li>
              <li>首次接臂先运行 <code>ilbench calibrate --side follower</code> 和 <code>--side leader</code>。</li>
              <li>可用 <code>ilbench hardware-check</code> 只读检查串口和电机。</li>
              <li>录制中可在「运行记录」页控制夹爪，或在终端执行 <code>ilbench gripper close</code>。</li>
              <li>异常 episode 会被质量检查标记，不要静默补帧。</li>
            </ul>
          </div>
        </section>
      </div>
    </div>
  </div>

  <CameraTestDialog
    v-if="cameraTestOpen"
    :default-fps="defaultCameraFps"
    @close="cameraTestOpen = false"
    @bound="onCameraBound"
    @unbound="onCameraUnbound"
  />
</template>

<style scoped>
.top-actions {
  margin-bottom: 18px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
}

.top-actions .safety-line {
  margin-top: 0;
}

.top-actions .form-actions {
  margin-top: 14px;
  padding-top: 0;
  border-top: 0;
}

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
  border: 1px solid #d9b9b0;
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
