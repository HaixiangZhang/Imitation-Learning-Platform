<script setup lang="ts">
import { computed, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'

import SideNav from './components/SideNav.vue'
import ToastStack from './components/ToastStack.vue'
import { useStudio } from './stores/studio'

const studio = useStudio()
const route = useRoute()
const pageTitle = computed(() => (route.meta.title as string) || '工作台')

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
})

onUnmounted(() => studio.stopHealthPolling())
</script>

<template>
  <div class="app-shell">
    <SideNav />
    <div class="main">
      <header class="topbar">
        <div class="topbar-path">
          <span class="topbar-title">{{ pageTitle }}</span>
        </div>
        <div class="topbar-status">
          <span class="connection" :data-state="studio.health" :title="healthTitle">
            <i class="dot" :data-ok="studio.health !== 'offline'"></i>
            {{ healthLabel }}
          </span>
        </div>
      </header>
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
      </main>
    </div>
    <ToastStack />
  </div>
</template>

<style scoped>
.topbar-status {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: none;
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
  border: 1px solid #d9b9b0;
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
