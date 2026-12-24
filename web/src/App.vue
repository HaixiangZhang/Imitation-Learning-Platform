<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'

import { useRoute } from 'vue-router'
import { api } from './api/client'
import SideNav from './components/SideNav.vue'
import SubSidebar from './components/SubSidebar.vue'
import { sidebarCollapsed } from './lib/layout'
import { resetSubNav, subCollapsed } from './lib/subnav'
import ToastStack from './components/ToastStack.vue'
import ColumnGrip from './components/ColumnGrip.vue'
import { usePanelResize } from './composables/usePanelResize'
import { useStudio } from './stores/studio'

const route = useRoute()
const hasSubNav = computed(() => route.name !== 'jobs' && route.name !== 'config')
const studio = useStudio()
const { layout, splitWidth, setSplit, resetPanels, saveLayout } = usePanelResize()
/** 前端构建版本，来自 web/package.json，构建期注入。 */
const appVersion = __APP_VERSION__
const buildTime = __BUILD_TIME__
const backendVersion = ref('')

const buildLabel = computed(() => {
  const date = new Date(buildTime)
  return Number.isNaN(date.getTime()) ? '未知' : date.toLocaleString('zh-CN', { hour12: false })
})

const versionMismatch = computed(
  () => Boolean(backendVersion.value) && backendVersion.value !== appVersion,
)

const versionTitle = computed(() => {
  if (versionMismatch.value) {
    return `前端构建 v${appVersion} 与后端 v${backendVersion.value} 不一致：后端提供的 static 目录可能是旧的 web/dist，请重新构建前端或重启服务`
  }
  return `前端构建 v${appVersion} · ${buildLabel.value}`
})

async function probeVersion() {
  try {
    const result = await api.get<{ version: string }>('/version', { silent: true })
    backendVersion.value = result.version
  } catch {
    backendVersion.value = ''
  }
}

const healthLabel = computed(() => {
  if (studio.health === 'online') return '服务正常'
  if (studio.health === 'offline') return '服务未连接'
  return '检测中'
})

const healthTitle = computed(() => {
  if (studio.health === 'offline') return studio.healthError || '无法连接本地服务'
  if (!studio.healthCheckedAt) return '正在检测后端服务'
  return `上次检测：${new Date(studio.healthCheckedAt).toLocaleTimeString('zh-CN', { hour12: false })}`
})

const bannerTitle = computed(() =>
  studio.health === 'offline' ? '无法连接本地服务' : '服务返回错误',
)

const bannerText = computed(() => {
  if (studio.error) return studio.error
  if (studio.health === 'offline') {
    return studio.healthError || '请确认后端进程仍在运行，然后重新连接。'
  }
  return ''
})

const showBanner = computed(() => Boolean(studio.error) || studio.health === 'offline')

async function retry() {
  studio.clearError()
  await Promise.all([studio.checkHealth(), studio.init()])
}

onMounted(() => {
  studio.init()
  studio.startHealthPolling()
  void probeVersion()
})

onUnmounted(() => studio.stopHealthPolling())
</script>

<template>
  <div class="app-shell" :class="{ 'no-sub': !hasSubNav, 'sub-open': hasSubNav && !subCollapsed, 'dual-focus': hasSubNav && sidebarCollapsed && subCollapsed }">
    <SideNav @save="saveLayout" @reset="resetPanels(); resetSubNav()">
      <div class="brand-status">
        <span class="version" :data-mismatch="versionMismatch" :title="versionTitle">
          v{{ appVersion }}
        </span>
        <span class="connection" :data-state="studio.health" :title="healthTitle" :aria-label="healthLabel">
          <i class="dot" :data-ok="studio.health !== 'offline'"></i>
          <span>{{ healthLabel }}</span>
        </span>
      </div>
    </SideNav>
    <SubSidebar v-if="hasSubNav" />
    <div class="main">
      <main class="content">
        <div v-if="showBanner" class="app-banner" role="alert">
          <div class="banner-text">
            <strong>{{ bannerTitle }}</strong>
            <span>{{ bannerText }}</span>
          </div>
          <div class="banner-actions">
            <button class="btn" type="button" @click="retry">重新连接</button>
            <button v-if="studio.error" class="btn ghost" type="button" @click="studio.clearError()">
              忽略
            </button>
          </div>
        </div>
        <RouterView />
        <Teleport v-if="layout" :to="layout">
          <ColumnGrip label="调整左右栏宽度" :width="splitWidth" :resize="setSplit" @reset="resetPanels" />
        </Teleport>
      </main>
    </div>
    <ToastStack />
  </div>
</template>

<style scoped>
.brand-status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px clamp(6px, 6cqi, 13px);
  margin: 10px 0 0 8px;
  flex: none;
}

.version {
  padding: 2px 7px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.02em;
  cursor: default;
}

.version[data-mismatch='true'] {
  border-color: var(--danger-line);
  background: var(--danger-soft);
  color: var(--danger);
}

.connection[data-state='offline'] {
  color: var(--danger);
}

.connection[data-state='unknown'] {
  color: var(--muted);
}

.connection[data-state='unknown'] .dot {
  background: var(--steel);
  box-shadow: 0 0 0 3px var(--steel-soft);
}

.app-banner {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
  margin-bottom: 22px;
  padding: 13px 16px;
  border: 1px solid var(--danger-line);
  border-left: 2px solid var(--danger);
  border-radius: 8px;
  background: var(--danger-soft);
}

.banner-text {
  display: grid;
  gap: 3px;
  min-width: 0;
  font-size: 12.5px;
  line-height: 1.55;
}

.banner-text strong {
  color: var(--danger);
  font-size: 13px;
  font-weight: 620;
}

.banner-text span {
  overflow-wrap: anywhere;
  color: var(--ink-soft);
  font-family: var(--font-mono);
  font-size: 11.5px;
}

.banner-actions {
  display: flex;
  flex: none;
  align-items: center;
  gap: 6px;
}

.banner-actions .btn {
  min-height: 30px;
  padding: 6px 11px;
  font-size: 11.5px;
}

@media (max-width: 640px) {
  .app-banner {
    flex-direction: column;
    gap: 10px;
  }
}
</style>
