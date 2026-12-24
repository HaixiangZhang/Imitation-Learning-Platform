<script setup lang="ts">
import { computed, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import { dragWidth } from '../composables/usePanelResize'
import { observeScreen, preferredWidth, saveSubNav, subCollapsed, subWidth } from '../lib/subnav'
import AppIcon from './AppIcon.vue'

const route = useRoute()
const width = computed(() => subWidth.value ?? preferredWidth.value)
const label = computed(() => subCollapsed.value ? '展开子侧边栏' : '收起子侧边栏')
onUnmounted(observeScreen())
function resize(value?: number) {
  subWidth.value = value === undefined ? undefined : Math.round(Math.min(420, Math.max(220, value)))
  saveSubNav()
}
function toggle() {
  subCollapsed.value = !subCollapsed.value
  saveSubNav()
}
</script>

<template>
  <aside class="sub-sidebar" :class="{ closed: subCollapsed }" :style="{ '--sub-width': width + 'px' }" aria-label="子侧边栏">
    <div class="sub-heading">
      <strong v-if="!subCollapsed">{{ route.meta.title }}</strong>
      <button type="button" class="icon-btn" :title="label" :aria-label="label"
        :aria-expanded="!subCollapsed" aria-controls="sub-content" @click="toggle">
        <AppIcon name="chevron" :size="18" />
      </button>
    </div>
    <div id="sub-content" v-show="!subCollapsed">
      <div id="subnav-top"></div>
      <div id="subnav-body"></div>
    </div>
    <div v-if="!subCollapsed" class="resize-grip sub-grip" role="separator" aria-orientation="vertical"
      aria-label="调整子侧边栏宽度" tabindex="0" :aria-valuenow="width" aria-valuemin="220" aria-valuemax="420"
      @pointerdown="dragWidth($event, width, resize)" @keydown.left.prevent="resize(width - 16)"
      @keydown.right.prevent="resize(width + 16)" @keydown.home.prevent="resize()" @dblclick="resize()" />
  </aside>
</template>
