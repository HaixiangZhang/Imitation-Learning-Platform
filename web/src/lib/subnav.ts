import { computed, ref, watch, type Ref } from 'vue'

export interface SubNavItem {
  title: string
  summary: string
  group: '参数' | '功能' | '工具'
  target?: string
  action?: () => void | Promise<unknown>
  active?: boolean
}

// 小屏偏好与桌面隔离，临时打开不会修改桌面布局。
const compact = window.matchMedia('(max-width: 1080px)')
const narrow = ref(compact.matches)
const desktopClosed = ref(false)
const mobileClosed = ref(true)
export const subWidth = ref<number>()
// 采集期间允许手动展开，结束或离开页面后恢复原偏好。
const recordingClosed = ref<boolean | null>(null)
export function useRecordingSidebar(recording: Ref<boolean>) {
  watch(recording, (active, _, onCleanup) => {
    if (!active) return
    recordingClosed.value = true
    onCleanup(() => { recordingClosed.value = null })
  }, { immediate: true })
}

const key = 'ilbench.subnav.v1'
try {
  const saved = JSON.parse(localStorage.getItem(key) || '{}')
  desktopClosed.value = saved.closed === true
  if (Number.isInteger(saved.width) && saved.width >= 220 && saved.width <= 420) subWidth.value = saved.width
} catch { /* 无效偏好使用默认值 */ }

export const subCollapsed = computed({
  get: () => recordingClosed.value ?? (narrow.value ? mobileClosed.value : desktopClosed.value),
  set(value: boolean) {
    if (recordingClosed.value !== null) recordingClosed.value = value
    else if (narrow.value) mobileClosed.value = value
    else desktopClosed.value = value
  },
})

export function saveSubNav() {
  try {
    localStorage.setItem(key, JSON.stringify({ closed: desktopClosed.value, width: subWidth.value }))
  } catch { /* 禁用存储时本页仍可调整 */ }
}

export function resetSubNav() {
  subWidth.value = undefined
  desktopClosed.value = false
  mobileClosed.value = true
  saveSubNav()
}

export function observeScreen() {
  function resize() {
    narrow.value = compact.matches
    mobileClosed.value = true
  }
  narrow.value = compact.matches
  compact.addEventListener('change', resize)
  return () => compact.removeEventListener('change', resize)
}
