<script setup lang="ts">
import { computed, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { SubNavItem } from '../lib/subnav'

const props = defineProps<{ items: SubNavItem[] }>()
const route = useRoute()
const router = useRouter()
const selected = defineModel<string>('section', { default: '' })
const groups = ['参数', '功能', '工具'] as const
const active = computed(() => props.items.find(item => item.active)
  ?? props.items.find(item => item.title === selected.value) ?? props.items[0])

async function locate(item: SubNavItem) {
  if (item.disabled) return
  // 离开子路由可能被未保存文档或遥操作安全检查阻止。
  if (item.to && item.to !== route.path && await router.push(item.to)) return
  selected.value = item.title
  await nextTick()
  const target = item.target ? document.querySelector<HTMLElement>(item.target) : null
  if (!target) return
  // 仅展开目标区域，不触发区域中的提交、预检或设备操作。
  const details = target.closest('details')
  if (details) details.open = true
  await nextTick()
  if (!target.isConnected) return
  if (!target.hasAttribute('tabindex') && target.tabIndex < 0) target.tabIndex = -1
  target.focus({ preventScroll: true })
  target.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}
</script>

<template>
  <Teleport to="#subnav-top">
    <nav aria-label="子页面导航">
      <template v-for="group in groups" :key="group">
        <div v-if="items.some(item => item.group === group)" class="sub-group">
          <div class="sub-label">{{ group }}</div>
          <a v-for="item in items.filter(entry => entry.group === group)" :key="item.title"
            class="sub-link" :href="item.to || route.fullPath" :aria-label="'定位' + item.title"
            :aria-disabled="item.disabled || undefined"
            :aria-current="item === active ? 'location' : undefined" @click.prevent="locate(item)">
            <span class="sub-text"><b>{{ item.title }}</b><small>{{ item.summary }}</small></span>
          </a>
        </div>
      </template>
    </nav>
  </Teleport>
</template>

<style scoped>
.sub-link[aria-disabled="true"] { cursor: not-allowed; opacity: 0.6; }
</style>
