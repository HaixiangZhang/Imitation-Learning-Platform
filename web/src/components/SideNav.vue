<script setup lang="ts">
import { useRoute } from 'vue-router'

import AppIcon from './AppIcon.vue'

const route = useRoute()

/** 前端构建版本，来自 web/package.json，构建期注入。 */
const version = `v${__APP_VERSION__}`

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
  <aside class="sidebar">
    <RouterLink to="/" class="brand">
      <span class="brand-name">WorkStation</span>
    </RouterLink>

    <nav class="nav" aria-label="主导航">
      <div v-for="group in groups" :key="group.label" class="nav-group">
        <div class="nav-group-label">{{ group.label }}</div>
        <RouterLink
          v-for="item in group.items"
          :key="item.to"
          :to="item.to"
          class="nav-item"
          :class="{ active: active(item.to) }"
        >
          <AppIcon :name="item.icon" class="nav-icon" />
          <span>{{ item.label }}</span>
        </RouterLink>
      </div>
    </nav>

    <div class="sidebar-footer">
      <span class="connection"><i class="dot"></i>仅本机访问</span>
      <span class="mono">var/jobs</span>
      <span>LeRobot · ilbench {{ version }}</span>
    </div>
  </aside>
</template>
