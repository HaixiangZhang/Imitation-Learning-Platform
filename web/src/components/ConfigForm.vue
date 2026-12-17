<script setup lang="ts">
import type { FieldSpec } from '../lib/config'
import { fieldTag, tagText } from '../lib/config'

defineProps<{
  fields: FieldSpec[]
  values: Record<string, any>
  disabled?: boolean
}>()
</script>

<template>
  <div class="form-grid">
    <label v-for="field in fields" :key="field.key" class="field" :class="{ wide: field.wide }">
      <span class="field-label">
        {{ field.label }}
        <span class="tag" :data-kind="fieldTag(field.key)">{{ tagText(field.key) }}</span>
      </span>

      <textarea
        v-if="field.type === 'json'"
        v-model="values[field.key]"
        :placeholder="field.placeholder"
        :disabled="disabled"
        spellcheck="false"
      />
      <select v-else-if="field.type === 'select'" v-model="values[field.key]" :disabled="disabled">
        <option v-for="option in field.options" :key="option" :value="option">{{ option }}</option>
      </select>
      <span v-else-if="field.type === 'boolean'" class="check-row">
        <input v-model="values[field.key]" type="checkbox" :disabled="disabled" />
        <span>{{ values[field.key] ? '已开启' : '已关闭' }}</span>
      </span>
      <input
        v-else-if="field.type === 'number'"
        v-model.number="values[field.key]"
        type="number"
        :placeholder="field.placeholder"
        :disabled="disabled"
      />
      <input
        v-else
        v-model="values[field.key]"
        :type="field.key === 'remote.token' ? 'password' : 'text'"
        :placeholder="field.placeholder"
        :disabled="disabled"
      />

      <span v-if="field.help" class="field-hint">{{ field.help }}</span>
    </label>
  </div>
</template>
