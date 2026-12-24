<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'

const choices = {
  light: { label: '浅色', icon: 'sun' },
  dark: { label: '深色', icon: 'moon' },
  citrus: { label: '青柠晨光', icon: 'sun' },
  system: { label: '跟随系统', icon: 'monitor' },
}
type Theme = keyof typeof choices
const key = 'ilbench.theme'
const preference = ref<Theme>('light')
try {
  const saved = localStorage.getItem(key)
  if (saved === 'citrus' || saved === 'dark' || saved === 'system') preference.value = saved
} catch { /* 隐私模式仍可在当前页面切换 */ }

const system = window.matchMedia('(prefers-color-scheme: dark)')
function apply() {
  const mode = preference.value === 'system' ? (system.matches ? 'dark' : 'light') : preference.value
  document.documentElement.dataset.theme = mode
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
  if (meta) meta.content = getComputedStyle(document.documentElement).getPropertyValue('--bone').trim()
}
apply()
watch(preference, () => {
  apply()
  try { localStorage.setItem(key, preference.value) } catch { /* 仅当前页面生效 */ }
})
system.addEventListener('change', apply)
onBeforeUnmount(() => system.removeEventListener('change', apply))
</script>

<template>
  <label class="icon-btn theme-picker" :title="'外观 · ' + choices[preference].label">
    <AppIcon :name="choices[preference].icon" />
    <span aria-hidden="true">外观</span>
    <select v-model="preference" aria-label="外观主题">
      <option v-for="(item, value) in choices" :key="value" :value="value">{{ item.label }}</option>
    </select>
  </label>
</template>

<style scoped>
.theme-picker { position: relative; width: auto; gap: 5px; padding: 0 6px; font-size: 12px; }
@container (max-width: 100px) {
  .theme-picker span { display: none; }
}
.theme-picker:focus-within { outline: 2px solid var(--clay); }
.theme-picker select {
  position: absolute; inset: 0; opacity: 0; width: 100%; height: 100%; min-width: 0;
  padding: 0; cursor: pointer;
}
</style>
