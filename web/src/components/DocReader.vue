<script setup lang="ts">
import { computed, h, type VNode } from 'vue'

const props = defineProps<{ source: string }>()
const emit = defineEmits<{ follow: [name: string] }>()

// Render the Markdown subset used in docs as Vue text nodes. Raw HTML stays inert.
function inline(line: string) {
  return line.split(/(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/g).map((part, index) => {
    if (index % 2 === 0) return part
    if (part.startsWith('`')) return h('code', part.slice(1, -1))
    if (part.startsWith('**')) return h('strong', part.slice(2, -2))
    const [label, target] = part.slice(1, -1).split('](')
    if (/^https?:\/\//i.test(target)) {
      return h('a', { href: target, target: '_blank', rel: 'noopener noreferrer' }, label)
    }
    const file = target.split('#')[0]
    if (/^[\w.-]+\.md$/i.test(file)) {
      return h('button', { type: 'button', onClick: () => emit('follow', file) }, label)
    }
    return part
  })
}

const blocks = computed(() => {
  const nodes: VNode[] = []
  const lines = props.source.split(/\r?\n/)
  const cells = (row: string) => row.trim().replace(/^\||\|$/g, '').split('|')
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim()
    if (!line) continue
    const heading = line.match(/^(#{1,6})\s+(.+)$/)
    if (line.startsWith('```')) {
      const start = ++i
      while (i < lines.length && !lines[i].trim().startsWith('```')) i++
      nodes.push(h('pre', h('code', lines.slice(start, i).join('\n'))))
    } else if (heading) {
      nodes.push(h('h' + heading[1].length, inline(heading[2])))
    } else if (line.startsWith('|') && /^\|[ :|-]+\|$/.test(lines[i + 1]?.trim() || '')) {
      const row = (text: string, tag: string) =>
        h('tr', cells(text).map(cell => h(tag, inline(cell.trim()))))
      const rows = []
      i++
      while (lines[i + 1]?.trim().startsWith('|')) rows.push(row(lines[++i], 'td'))
      nodes.push(h('table', [h('thead', row(line, 'th')), h('tbody', rows)]))
    } else if (/^[-*] /.test(line)) {
      const items = [h('li', inline(line.slice(2)))]
      while (/^[-*] /.test(lines[i + 1] || '')) items.push(h('li', inline(lines[++i].slice(2))))
      nodes.push(h('ul', items))
    } else {
      nodes.push(h('p', inline(line)))
    }
  }
  return nodes
})
const Body = () => blocks.value
</script>

<template>
  <article class="reader" tabindex="0"><Body /></article>
</template>

<style scoped>
.reader { padding: 0 12px; max-height: 62vh; overflow: auto; overflow-wrap: anywhere; line-height: 1.75; font-size: 14px; }
.reader :deep(h1) { font-size: 22px; }
.reader :deep(h2) { font-size: 18px; border-bottom: 1px solid var(--line); }
.reader :deep(h3) { font-size: 16px; }
.reader :deep(pre) { padding: 12px; overflow: auto; background: var(--bone); }
.reader :deep(code) { font: 12px/1.6 var(--font-mono); background: var(--bone); }
.reader :deep(table) { width: 100%; border-collapse: collapse; }
.reader :deep(:is(td, th)) { padding: 5px; border: 1px solid var(--line); text-align: left; }
.reader :deep(:is(a, button)) { color: inherit; text-decoration: underline; cursor: pointer; }
</style>
