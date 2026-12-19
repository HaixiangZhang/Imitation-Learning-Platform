import { onMounted, shallowRef, watch } from 'vue'
import { captureLayout, pageLayout, parametersFolded, tuningFolded, tuningWidth, saveDefaults, savingLayout } from '../lib/layout'
import { useToast } from './useToast'
import { useRoute } from 'vue-router'

/** 捕获当前指针，移出窄分隔条后仍可拖动，松手或取消时自动结束。 */
export function dragWidth(event: PointerEvent, initial: number, update: (width: number) => void) {
  if (!event.isPrimary || event.button !== 0) return
  event.preventDefault()
  const handle = event.currentTarget as HTMLElement
  handle.setPointerCapture(event.pointerId)
  const move = (next: PointerEvent) => {
    if (next.pointerId === event.pointerId) update(initial + next.clientX - event.clientX)
  }
  handle.addEventListener('pointermove', move)
  handle.addEventListener('lostpointercapture', () => handle.removeEventListener('pointermove', move), { once: true })
}

export function usePanelResize() {
  const route = useRoute()
  const layout = shallowRef<HTMLElement | null>(null)

  function locate() {
    layout.value = document.querySelector<HTMLElement>(
      '.content > :is(.wide-layout, .experiment-layout, .setup-layout, .jobs-layout, .config-layout, .dashboard-grid)',
    )
    restoreSplit()
  }

  function restoreSplit() {
    const split = pageLayout(route.path)?.split
    if (layout.value && split) {
      layout.value.style.setProperty('--split-width', split + 'px')
      layout.value.classList.add('split-adjusted')
    }
  }

  onMounted(locate)
  watch(() => route.path, (_, previous) => {
    if (layout.value) captureLayout(previous, layout.value)
  }, { flush: 'pre' })

  async function saveLayout() {
    if (savingLayout.value) return
    savingLayout.value = true
    try {
      await saveDefaults(route.path, layout.value)
      useToast().push('ok', '已将侧边栏和各页面布局保存到 web/src/layout.defaults.json')
    } catch (cause) {
      if (cause instanceof Error) useToast().push('error', cause.message)
    } finally {
      savingLayout.value = false
    }
  }
  watch(() => route.path, locate, { flush: 'post' })

  function splitWidth() {
    return layout.value ? parseFloat(getComputedStyle(layout.value).gridTemplateColumns) : 0
  }

  function setSplit(width: number) {
    const el = layout.value
    if (!el) return
    const bounded = Math.min(Math.max(width, 280), el.clientWidth - 320)
    el.style.setProperty('--split-width', bounded + 'px')
    el.classList.add('split-adjusted')
    // 手动缩过的卡片重新填满各自的列，避免列变宽时留下空隙。
    el.querySelectorAll<HTMLElement>('.panel').forEach(panel => panel.style.removeProperty('width'))
  }

  function resetPanels() {
    if (route.path === '/train') {
      tuningFolded.value = false
      tuningWidth.value = undefined
    }
    if (route.path === '/record') parametersFolded.value = false
    layout.value?.style.removeProperty('--split-width')
    layout.value?.classList.remove('split-adjusted')
    document.querySelectorAll<HTMLElement>('.content .panel').forEach(panel => {
      panel.style.removeProperty('width')
      panel.style.removeProperty('height')
    })
  }

  return { layout, splitWidth, setSplit, resetPanels, saveLayout }
}
