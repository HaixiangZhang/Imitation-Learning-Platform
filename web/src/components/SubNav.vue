<script setup lang="ts">
import { computed, nextTick, watch } from 'vue'
import { useRoute } from 'vue-router'
import { preferredWidth, type SubNavItem } from '../lib/subnav'
import AppIcon from './AppIcon.vue'

const props = withDefaults(defineProps<{ items: SubNavItem[]; width?: number }>(), { width: 252 })
const route = useRoute()
const selected = defineModel<string>('section', { default: '' })
const groups = ['参数', '功能'] as const
const active = computed(() => props.items.find(item => item.active)
  ?? props.items.find(item => item.title === selected.value) ?? props.items[0])
watch(() => props.width, value => { preferredWidth.value = value }, { immediate: true })

async function locate(item: SubNavItem) {
  await item.action?.()
  selected.value = item.title
  await nextTick()
  const target = item.target ? document.querySelector<HTMLElement>(item.target) : null
  if (!target) return
  // 仅展开目标区域，不触发区域中的提交、预检或设备操作。
  const panel = target.closest('.fold-panel.is-collapsed')
  panel?.querySelector<HTMLButtonElement>(':scope > .panel-head > .fold-toggle')?.click()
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
            class="sub-link" :href="route.fullPath" :aria-label="'定位' + item.title"
            :aria-current="item === active ? 'location' : undefined" @click.prevent="locate(item)">
            <span class="sub-icon"><AppIcon :name="item.icon" :size="17" /></span>
            <span class="sub-text"><b>{{ item.title }}</b><small>{{ item.summary }}</small></span>
            <AppIcon class="sub-arrow" name="arrow" />
          </a>
        </div>
      </template>
    </nav>
  </Teleport>
</template>
