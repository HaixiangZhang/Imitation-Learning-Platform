import { reactive } from 'vue'

export interface ToastMessage {
  id: number
  kind: 'ok' | 'error' | 'info'
  text: string
}

const messages = reactive<ToastMessage[]>([])
let sequence = 0

export function useToast() {
  function remove(id: number) {
    const index = messages.findIndex((message) => message.id === id)
    if (index >= 0) messages.splice(index, 1)
  }

  function push(kind: ToastMessage['kind'], text: string) {
    const id = ++sequence
    messages.push({ id, kind, text })
    window.setTimeout(() => remove(id), 4200)
    return id
  }

  return { messages, push, remove }
}
