import { ref, type Directive } from 'vue'
import source from '../layout.defaults.json'
import { api } from '../api/client'

interface Size { width?: number | null; height?: number | null }
interface PageLayout { tuningWidth?: number | null; split?: number | null; folded?: boolean; panels: Record<string, Size> }
interface Defaults { start?: string; width: number; collapsed: boolean; pages: Record<string, PageLayout> }

let defaults: Defaults = source
const changes: Record<string, PageLayout> = {}
export const sidebarWidth = ref(defaults.width)
export const sidebarCollapsed = ref(defaults.collapsed)
export const savingLayout = ref(false)
export const tuningWidth = ref<number>()
export const tuningFolded = ref(false)
export const parametersFolded = ref(false)
if (import.meta.hot) import.meta.hot.accept('../layout.defaults.json', () => {})

export function pageLayout(path: string) {
  return changes[path] ?? defaults.pages[path]
}

function applySize(el: HTMLElement, size?: Size) {
  el.style.width = size?.width ? size.width + 'px' : ''
  el.style.height = size?.height ? size.height + 'px' : ''
}

export const panelSize: Directive<HTMLElement> = {
  mounted(el) {
    applySize(el, pageLayout(location.pathname)?.panels[el.dataset.layoutId!])
  },
}

export function resetSidebar() {
  sidebarWidth.value = defaults.width
  sidebarCollapsed.value = defaults.collapsed
}

export function resetPage(path: string) {
  delete changes[path]
  const saved = defaults.pages[path]
  if (path === '/train') {
    tuningFolded.value = Boolean(saved?.folded)
    tuningWidth.value = saved?.tuningWidth ?? undefined
  }
  if (path === '/record') parametersFolded.value = Boolean(saved?.folded)
  document.querySelectorAll<HTMLElement>(':is(.content, #subnav-body) .panel[data-layout-id]').forEach(el => {
    applySize(el, saved?.panels[el.dataset.layoutId!])
  })
}

// 在路由首次挂载前读取，避免迟到的响应覆盖已经拖动的尺寸。
export async function loadDefaults() {
  try {
    const result = await api.get<Defaults>('/layout', { silent: true, timeoutMs: 3000 })
    if (result.pages) defaults = result
  } catch {
    // 后端离线时使用打包进前端的源码布局。
  }
  resetSidebar()
  tuningWidth.value = defaults.pages['/train']?.tuningWidth ?? undefined
  tuningFolded.value = Boolean(defaults.pages['/train']?.folded)
  parametersFolded.value = Boolean(defaults.pages['/record']?.folded)
  return defaults.start
}

export function captureLayout(page: string, layout: HTMLElement | null) {
  const sizes = { ...pageLayout(page)?.panels }
  for (const el of document.querySelectorAll<HTMLElement>(':is(.content, #subnav-body) .panel[data-layout-id]')) {
    const width = Math.round(parseFloat(el.style.width)) || undefined
    const height = Math.round(parseFloat(el.style.height)) || undefined
    const id = el.dataset.layoutId!
    if (width || height) sizes[id] = { width, height }
    else delete sizes[id]
  }
  const split = Math.round(parseFloat(layout?.style.getPropertyValue('--split-width') || '')) || undefined
  changes[page] = {
    split, panels: sizes, tuningWidth: page === '/train' ? tuningWidth.value : undefined,
    folded: page === '/train' ? tuningFolded.value : page === '/record' && parametersFolded.value,
  }
}

export async function saveDefaults(page: string, layout: HTMLElement | null) {
  captureLayout(page, layout)
  const snapshot = { ...changes }
  const result = await api.post<Defaults>('/layout', {
    page, width: sidebarWidth.value, collapsed: sidebarCollapsed.value, layout: snapshot[page], changes: snapshot,
  })
  if (!result.pages?.[page]) throw new Error('布局未写入，请检查工作台后端版本')
  defaults = result
  for (const key of Object.keys(snapshot)) {
    if (snapshot[key] === changes[key]) delete changes[key]
  }
}
