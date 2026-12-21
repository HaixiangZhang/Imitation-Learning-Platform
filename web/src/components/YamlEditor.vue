<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { defaultKeymap, history, historyKeymap } from '@codemirror/commands'
import { highlightSelectionMatches, searchKeymap } from '@codemirror/search'
import { autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap } from '@codemirror/autocomplete'
import { EditorState, Transaction } from '@codemirror/state'
import {
  EditorView, lineNumbers, highlightActiveLineGutter, highlightSpecialChars, drawSelection,
  dropCursor, rectangularSelection, crosshairCursor, highlightActiveLine, keymap,
} from '@codemirror/view'
import { yaml } from '@codemirror/lang-yaml'
import {
  HighlightStyle, syntaxHighlighting, foldGutter, foldKeymap, indentOnInput, bracketMatching,
} from '@codemirror/language'
import { tags } from '@lezer/highlight'

const props = defineProps<{
  modelValue: string
  path: string
}>()

const emit = defineEmits<{
  'update:modelValue': [value: string]
  cursor: [line: number, column: number]
}>()

const host = ref<HTMLElement>()
const states = new Map<string, EditorState>()
let view: EditorView | null = null
let syncing = false

const theme = EditorView.theme(
  {
    '&': {
      height: '100%',
      backgroundColor: 'transparent',
      color: 'var(--ink)',
      fontSize: '12.5px',
    },
    '.cm-scroller': {
      fontFamily: 'var(--font-mono)',
      lineHeight: '1.75',
    },
    '.cm-content': { padding: '14px 0', caretColor: 'var(--clay)' },
    '.cm-gutters': {
      border: 'none',
      backgroundColor: 'transparent',
      color: 'var(--muted)',
      paddingRight: '10px',
    },
    '.cm-activeLine': { backgroundColor: 'color-mix(in srgb, var(--clay) 8%, transparent)' },
    '.cm-activeLineGutter': { backgroundColor: 'transparent', color: 'var(--clay)' },
    '&.cm-focused': { outline: 'none' },
    '.cm-selectionBackground, &.cm-focused .cm-selectionBackground, ::selection': {
      backgroundColor: 'var(--clay-soft) !important',
    },
    '.cm-cursor': { borderLeftColor: 'var(--clay)' },
    '.cm-searchMatch': { backgroundColor: 'var(--sage-soft)' },
  },
  { dark: false },
)

const highlight = HighlightStyle.define([
  { tag: tags.comment, color: 'var(--muted)', fontStyle: 'italic' },
  { tag: tags.propertyName, color: 'var(--ink)', fontWeight: '650' },
  { tag: tags.string, color: 'var(--ink-soft)' },
  { tag: tags.number, color: 'var(--clay)' },
  { tag: tags.bool, color: 'var(--clay)' },
  { tag: tags.null, color: 'var(--muted)' },
  { tag: tags.atom, color: 'var(--clay)' },
  { tag: tags.punctuation, color: 'var(--muted)' },
])

function build(content: string): EditorState {
  return EditorState.create({
    doc: content,
    extensions: [
      lineNumbers(), highlightActiveLineGutter(), highlightSpecialChars(), history(), foldGutter(),
      drawSelection(), dropCursor(), EditorState.allowMultipleSelections.of(true), indentOnInput(),
      bracketMatching(), closeBrackets(), autocompletion(), rectangularSelection(), crosshairCursor(),
      highlightActiveLine(), highlightSelectionMatches(),
      keymap.of([...closeBracketsKeymap, ...defaultKeymap, ...searchKeymap, ...historyKeymap,
        ...foldKeymap, ...completionKeymap]),
      yaml(),
      theme,
      syntaxHighlighting(highlight),
      EditorView.updateListener.of((update) => {
        if (update.docChanged && !syncing) {
          emit('update:modelValue', update.state.doc.toString())
        }
        if (update.docChanged || update.selectionSet) {
          const head = update.state.selection.main.head
          const line = update.state.doc.lineAt(head)
          emit('cursor', line.number, head - line.from + 1)
        }
      }),
    ],
  })
}

/** 每个文件保留独立的 EditorState，切换标签后 undo/redo 历史仍然可用。 */
function stateFor(path: string, content: string): EditorState {
  const stored = states.get(path)
  if (!stored) {
    const created = build(content)
    states.set(path, created)
    return created
  }
  if (stored.doc.toString() === content) return stored
  const next = stored.update({
    changes: { from: 0, to: stored.doc.length, insert: content },
    annotations: Transaction.addToHistory.of(false),
  }).state
  states.set(path, next)
  return next
}

function reportCursor() {
  if (!view) return
  const head = view.state.selection.main.head
  const line = view.state.doc.lineAt(head)
  emit('cursor', line.number, head - line.from + 1)
}

function revealLine(line: number) {
  if (!view) return
  const target = Math.min(Math.max(line, 1), view.state.doc.lines)
  const info = view.state.doc.line(target)
  view.dispatch({
    selection: { anchor: info.from, head: info.to },
    scrollIntoView: true,
  })
  view.focus()
}

onMounted(() => {
  view = new EditorView({ state: stateFor(props.path, props.modelValue), parent: host.value! })
})

onBeforeUnmount(() => {
  view?.destroy()
  view = null
  states.clear()
})

watch(
  () => props.path,
  (next, previous) => {
    if (!view) return
    if (previous) states.set(previous, view.state)
    view.setState(stateFor(next, props.modelValue))
    reportCursor()
    const head = view.state.selection.main.head
    if (head > 0) {
      view.dispatch({ effects: EditorView.scrollIntoView(head, { y: 'center' }) })
    }
  },
)

watch(
  () => props.modelValue,
  (value) => {
    if (!view) return
    const current = view.state.doc.toString()
    if (value === current) return
    syncing = true
    view.dispatch({ changes: { from: 0, to: current.length, insert: value } })
    syncing = false
  },
)

defineExpose({ revealLine })
</script>

<template>
  <div ref="host" class="yaml-editor"></div>
</template>

<style scoped>
.yaml-editor {
  height: 100%;
  overflow: hidden;
}

.yaml-editor :deep(.cm-editor) {
  height: 100%;
}

.yaml-editor :deep(.cm-scroller) {
  overflow: auto;
}
</style>
