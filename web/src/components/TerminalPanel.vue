<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import '@xterm/xterm/css/xterm.css'

const stateLabels = {
  connecting: '连接中',
  open: '已连接',
  closed: '已断开',
} as const

const state = ref<keyof typeof stateLabels>('connecting')
const hostEl = ref<HTMLElement | null>(null)

let term: Terminal | null = null
let fit: FitAddon | null = null
let socket: WebSocket | null = null
let observer: ResizeObserver | null = null
let inputSub: { dispose: () => void } | null = null
let pending: string[] = []
let sizeFrame = 0

function token() {
  return new URLSearchParams(location.search).get('token') ?? ''
}

function send(message: unknown) {
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message))
}

function sendInput(data: string) {
  if (socket?.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify({ type: 'input', data }))
  } else {
    pending.push(data)
  }
}

function syncSize() {
  const element = hostEl.value
  if (!term || !fit || !element || element.clientWidth < 10 || element.clientHeight < 10) return
  fit.fit()
  send({ type: 'resize', cols: term.cols, rows: term.rows })
}

function scheduleSize() {
  if (sizeFrame) return
  sizeFrame = requestAnimationFrame(() => {
    sizeFrame = 0
    syncSize()
  })
}

function connect() {
  disconnect()
  state.value = 'connecting'
  const protocol = location.protocol === 'https:' ? 'wss' : 'ws'
  const value = token()
  const query = value ? `?token=${encodeURIComponent(value)}` : ''
  const next = new WebSocket(`${protocol}://${location.host}/api/terminal/ws${query}`)
  socket = next
  next.onopen = () => {
    state.value = 'open'
    term?.writeln('\x1b[38;5;245m[环境终端已连接]\x1b[0m')
    syncSize()
    const queued = pending
    pending = []
    for (const item of queued) sendInput(item)
    term?.focus()
  }
  next.onmessage = (event) => {
    if (typeof event.data === 'string') term?.write(event.data)
  }
  next.onclose = () => {
    state.value = 'closed'
    term?.writeln('\x1b[38;5;245m[环境终端已断开]\x1b[0m')
  }
  next.onerror = () => {
    state.value = 'closed'
  }
}

function disconnect() {
  if (!socket) return
  socket.onopen = null
  socket.onmessage = null
  socket.onclose = null
  socket.onerror = null
  socket.close()
  socket = null
}

function ensureConnected() {
  if (!socket || socket.readyState > WebSocket.OPEN) connect()
}

function run(command: string) {
  ensureConnected()
  sendInput(command + '\r')
  term?.focus()
}

function interrupt() {
  ensureConnected()
  sendInput('\u0003')
  term?.focus()
}

function clear() {
  term?.clear()
}

function focus() {
  term?.focus()
}

function onPaste(event: ClipboardEvent) {
  const text = event.clipboardData?.getData('text/plain')
  if (!text) return
  event.preventDefault()
  event.stopPropagation()
  sendInput(text)
}

defineExpose({ run })

onMounted(() => {
  const element = hostEl.value
  if (!element) return
  term = new Terminal({
    cursorBlink: true,
    fontFamily: "'SFMono-Regular', ui-monospace, 'Cascadia Code', Menlo, Consolas, monospace",
    fontSize: 11.5,
    lineHeight: 1.45,
    scrollback: 5000,
    theme: {
      background: '#1e1d1a',
      foreground: '#e8e4da',
      cursor: '#c9c3b7',
      selectionBackground: 'rgba(201, 195, 183, 0.25)',
    },
  })
  fit = new FitAddon()
  term.loadAddon(fit)
  term.open(element)
  inputSub = term.onData(sendInput)
  element.addEventListener('paste', onPaste, true)
  observer = new ResizeObserver(scheduleSize)
  observer.observe(element)
  requestAnimationFrame(() => {
    syncSize()
    connect()
  })
})

onBeforeUnmount(() => {
  if (sizeFrame) cancelAnimationFrame(sizeFrame)
  sizeFrame = 0
  observer?.disconnect()
  observer = null
  hostEl.value?.removeEventListener('paste', onPaste, true)
  disconnect()
  pending = []
  inputSub?.dispose()
  inputSub = null
  term?.dispose()
  term = null
  fit = null
})
</script>

<template>
  <div class="terminal-shell">
    <div class="terminal-head">
      <span class="terminal-state" :data-state="state">
        <i></i>{{ stateLabels[state] }}
      </span>
      <span class="terminal-cwd mono">项目根目录</span>
      <div class="terminal-actions">
        <button class="terminal-btn" type="button" title="发送 Ctrl+C" @click="interrupt">Ctrl+C</button>
        <button class="terminal-btn" type="button" @click="clear">清屏</button>
        <button class="terminal-btn" type="button" @click="connect">重连</button>
      </div>
    </div>

    <div ref="hostEl" class="terminal-host" @click="focus"></div>
  </div>
</template>

<style scoped>
.terminal-shell {
  display: grid;
  overflow: hidden;
  border-radius: var(--radius-sm);
  background: #1e1d1a;
}

.terminal-head {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 12px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.09);
  color: rgba(245, 243, 238, 0.58);
  font-family: var(--font-mono);
  font-size: 10.5px;
}

.terminal-state {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #b9b3a7;
}

.terminal-state i {
  width: 5px;
  height: 5px;
  border-radius: 999px;
  background: var(--amber);
}

.terminal-state[data-state='open'] i {
  background: #8faf89;
}

.terminal-state[data-state='closed'] i {
  background: #b05a4d;
}

.terminal-cwd {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.terminal-actions {
  display: flex;
  gap: 4px;
  margin-left: auto;
}

.terminal-btn {
  padding: 4px 8px;
  border: 1px solid rgba(255, 255, 255, 0.12);
  border-radius: 5px;
  background: transparent;
  color: rgba(245, 243, 238, 0.7);
  font-family: var(--font-mono);
  font-size: 10.5px;
  line-height: 1.4;
  cursor: pointer;
}

.terminal-btn:hover {
  border-color: rgba(255, 255, 255, 0.28);
  color: #f5f3ee;
}

.terminal-host {
  height: 450px;
  padding: 10px 12px;
}

.terminal-host :deep(.xterm) {
  height: 100%;
}

.terminal-host :deep(.xterm-viewport) {
  background: transparent !important;
}

@media (max-width: 900px) {
  .terminal-host {
    height: 340px;
  }
}
</style>
