<script setup lang="ts">
import { ref } from 'vue'
import { api } from '../api/client'
import { errorMessage } from '../lib/format'

type Preview = { ticket: string; threshold: number; processes: { pid: number; name: string; mib: number }[] }
const busy = ref(false)
const message = ref('')
const emit = defineEmits<{ refresh: [] }>()

async function cleanup() {
  if (busy.value) return
  busy.value = true
  message.value = ''
  try {
    const { ticket, threshold, processes } = await api.post<Preview>('/gpu/preview', {}, { silent: true })
    if (!processes.length) {
      message.value = '没有占用达到 ' + threshold + ' MiB 的当前用户计算进程。'
      return
    }
    const rows = processes.map(p => p.name + '  ·  PID ' + p.pid + '  ·  ' + p.mib + ' MiB')
    if (!window.confirm(['关闭以下显存占用 ≥ ' + threshold + ' MiB 的计算进程？', ...rows,
      '', '可能包含其他项目的训练或推理，未保存的进度会丢失。请确认设备已停用。'].join('\n'))) return
    const result = await api.post<{ sent: number[]; skipped: number[] }>('/gpu/terminate', { ticket, confirm: true }, { silent: true })
    message.value = '已请求退出 ' + result.sent.length + ' 个进程，跳过 ' + result.skipped.length + ' 个。显存释放后可重新估算。'
    emit('refresh')
  } catch (cause) {
    message.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <button class="btn" type="button" :disabled="busy" @click="cleanup">
    {{ busy ? '处理中…' : '关闭高显存进程' }}
  </button>
  <span v-if="message" class="note" role="status">{{ message }}</span>
</template>
