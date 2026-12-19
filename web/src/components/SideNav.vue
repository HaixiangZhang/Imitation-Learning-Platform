<script setup lang="ts">
import { sidebarWidth as width, sidebarCollapsed as collapsed, savingLayout } from '../lib/layout'
import { useRoute } from 'vue-router'

import { dragWidth } from '../composables/usePanelResize'
import AppIcon from './AppIcon.vue'

const route = useRoute()
const emit = defineEmits<{ reset: []; save: [] }>()

function setWidth(next: number) {
  width.value = Math.round(Math.min(360, Math.max(168, next)))
}

function reset() {
  collapsed.value = false
  width.value = 232
  emit('reset')
}

const groups = [
  {
    label: '实验',
    items: [
      { to: '/', label: '工作台', icon: 'home' },
      { to: '/setup', label: '环境准备', icon: 'terminal' },
      { to: '/record', label: '数据采集', icon: 'record' },
      { to: '/inspect', label: '数据集检查', icon: 'inspect' },
      { to: '/train', label: '模型训练', icon: 'train' },
      { to: '/inference', label: '模型推理', icon: 'inference' },
      { to: '/evaluate', label: '实验评估', icon: 'evaluate' },
    ],
  },
  {
    label: '管理',
    items: [
      { to: '/jobs', label: '运行记录', icon: 'jobs' },
      { to: '/config', label: '配置中心', icon: 'config' },
    ],
  },
]

function active(to: string) {
  return to === '/' ? route.path === '/' : route.path.startsWith(to)
}
</script>

<template>
  <aside class="sidebar" :class="{ collapsed }" :style="{ '--sidebar-width': width + 'px' }">
    <div class="brand-row">
      <RouterLink to="/" class="brand" aria-label="WorkStation">
        <span class="brand-name">WorkStation</span>
        <span class="brand-initial" aria-hidden="true">W</span>
      </RouterLink>
      <button
        type="button"
        class="icon-btn nav-toggle"
        :title="collapsed ? '展开侧边栏' : '收起侧边栏'"
        :aria-label="collapsed ? '展开侧边栏' : '收起侧边栏'"
        :aria-expanded="!collapsed"
        @click="collapsed = !collapsed"
      >
        <AppIcon name="chevron" />
      </button>
    </div>

    <slot />

    <nav class="nav" aria-label="主导航">
      <div v-for="group in groups" :key="group.label" class="nav-group">
        <div class="nav-group-label">{{ group.label }}</div>
        <RouterLink
          v-for="item in group.items"
          :key="item.to"
          :to="item.to"
          :title="item.label"
          :aria-label="item.label"
          class="nav-item"
          :class="{ active: active(item.to) }"
        >
          <AppIcon :name="item.icon" class="nav-icon" />
          <span>{{ item.label }}</span>
        </RouterLink>
      </div>
    </nav>

    <div class="layout-actions">
      <button type="button" class="icon-btn" title="保存当前布局到前端源码" aria-label="保存当前布局"
        :disabled="savingLayout" @click="emit('save')">
        <AppIcon name="save" />
      </button>
      <button type="button" class="icon-btn" title="恢复默认布局" aria-label="恢复默认布局" @click="reset">
        <AppIcon name="refresh" />
      </button>
    </div>
    <div
      v-if="!collapsed"
      class="sidebar-grip resize-grip"
      role="separator"
      aria-orientation="vertical"
      aria-label="调整侧边栏宽度"
      :aria-valuenow="width"
      aria-valuemin="168"
      aria-valuemax="360"
      title="拖动或按左右键调整侧边栏宽度，双击恢复默认宽度"
      tabindex="0"
      @pointerdown="dragWidth($event, width, setWidth)"
      @keydown.left.prevent="setWidth(width - 16)"
      @keydown.right.prevent="setWidth(width + 16)"
      @keydown.home.prevent="setWidth(232)"
      @dblclick="setWidth(232)"
    />
  </aside>
</template>
