<script setup lang="ts">
defineProps<{ title: string }>()
</script>

<template>
  <section class="panel">
    <header class="panel-head">
      <h2 class="panel-title">{{ title }}</h2>
      <div v-if="$slots.actions" class="section-actions"><slot name="actions" /></div>
    </header>
    <slot />
  </section>
</template>

<style scoped>
.section-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
</style>
