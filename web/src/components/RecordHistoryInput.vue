<script setup lang="ts">
import AppIcon from './AppIcon.vue'
import DeleteButton from './DeleteButton.vue'
import { nextTick, ref, useId } from 'vue'

const props = defineProps<{
  id: string
  label: string
  options: string[]
  optionLabels?: ReadonlyMap<string, string>
  readOnlyList?: boolean
  emptyText?: string
  placeholder?: string
  disabled: boolean
}>()
const emit = defineEmits<{ remove: [option: string]; select: [option: string] }>()
function leave(event: FocusEvent) {
  if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null)) open.value = false
}
const value = defineModel<string>({ required: true })
const listId = useId()
const listLabel = () => props.id === 'dataset.root' ? '可用数据集' : props.label + '历史'
const open = ref(false)
const active = ref(-1)
const input = ref<HTMLInputElement | HTMLTextAreaElement>()

function show() {
  active.value = -1
  open.value = true
}

defineExpose({
  openOptions() {
    input.value?.focus()
    show()
  },
})

function choose(option: string) {
  value.value = option
  emit('select', option)
  open.value = false
}

function move(step: number) {
  const count = props.options.length
  open.value = true
  if (!count) return
  active.value = active.value < 0 ? (step > 0 ? 0 : count - 1) : (active.value + step + count) % count
  nextTick(() => document.getElementById(`${listId}-${active.value}`)?.scrollIntoView({ block: 'nearest' }))
}

function toggle() {
  const wasOpen = open.value
  input.value?.focus()
  open.value = !wasOpen
  active.value = -1
}
</script>

<template>
  <div class="history" @focusout="leave" @keydown.esc="open = false">
    <textarea
      v-if="id === 'task.instruction'"
      :id="id" ref="input" v-model="value" rows="2" role="combobox" autocomplete="off"
      :aria-label="label" :aria-expanded="open" :aria-controls="listId"
      :aria-activedescendant="open && active >= 0 ? listId + '-' + active : undefined"
      :placeholder="placeholder" :disabled="disabled"
      @focus="show" @click="show" @input="open = false; active = -1"
      @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)"
      @keydown.enter.prevent="open && active >= 0 && choose(options[active])" @keydown.esc="open = false"
    />
    <input
      v-else
      :id="id"
      ref="input"
      v-model="value"
      role="combobox"
      autocomplete="off"
      :aria-label="label"
      :aria-expanded="open"
      :aria-controls="listId"
      :aria-activedescendant="open && active >= 0 ? listId + '-' + active : undefined"
      :placeholder="placeholder"
      :disabled="disabled"
      @focus="show"
      @click="show"
      @input="open = false; active = -1"

      @keydown.down.prevent="move(1)"
      @keydown.up.prevent="move(-1)"
      @keydown.enter.prevent="open && active >= 0 && choose(options[active])"
      @keydown.esc="open = false"
    />
    <button
      type="button"
      class="toggle"
      tabindex="-1"
      :aria-label="(open ? '收起' : '展开') + listLabel()"
      :aria-expanded="open"
      :disabled="disabled"
      @mousedown.prevent
      @click="toggle"
    ><AppIcon name="chevron" /></button>
    <ul v-show="open" :id="listId" role="listbox" :aria-label="listLabel()">
      <li v-if="!options.length" class="empty">{{ emptyText || '保存参数后可在此选择历史记录' }}</li>
      <li v-for="(option, index) in options" :key="option" role="presentation">
        <span
          :id="listId + '-' + index" role="option" :aria-selected="index === active"
          @mousedown.prevent @click="choose(option)"
        ><strong v-if="optionLabels?.has(option)">{{ optionLabels.get(option) }}</strong>{{ option }}</span>
        <DeleteButton v-if="!readOnlyList"
          :label="'删除' + listLabel() + '项 ' + option"
          :message="`从${label}历史中永久移除「${option}」？若当前选中该项，会同时清空该字段。不会删除数据集文件夹。`"
          :disabled="disabled"
          @confirm="active = -1; emit('remove', option)"
        />
      </li>
    </ul>
  </div>
</template>

<style scoped>
.history { position: relative; min-width: 0; }
.history input, .history textarea { padding-right: 36px; display: block; }
.history textarea { min-height: 64px; field-sizing: content; font: inherit; font-size: 13px; line-height: 1.55; }
.toggle {
  position: absolute;
  inset: 0 0 0 auto;
  width: 36px;
  border: none;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
}
.toggle[aria-expanded="true"] svg { transform: rotate(180deg); }
ul {
  position: absolute;
  z-index: 5;
  top: 100%;
  width: 100%;
  max-height: 210px;
  overflow: auto;
  margin: 4px 0 0;
  padding: 4px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-sm);
  box-shadow: 0 6px 18px #07172c14;
  background: var(--paper);
  list-style: none;
}
li { display: flex; align-items: center; gap: 6px; font-size: 13px; }
li [role="option"] { flex: 1; min-width: 0; padding: 8px; overflow-wrap: anywhere; cursor: pointer; }
li strong { display: block; color: var(--clay); }
li:has([aria-selected="true"]), li:hover { background: var(--bone); }
.empty { color: var(--muted); cursor: default; }
</style>
