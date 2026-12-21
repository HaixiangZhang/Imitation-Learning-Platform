// 与后端默认快照同一数量级。此处按 UTF-16 截断，SSE 偏移始终取服务端 log_size。
const LIMIT = 60_000

export function logTail(previous: string, chunk: string): string {
  const text = chunk.length >= LIMIT ? chunk : previous + chunk
  if (text.length < LIMIT) return text
  let start = text.length - LIMIT
  const first = text.charCodeAt(start)
  if (first >= 0xdc00 && first <= 0xdfff) start++
  return text.slice(start)
}
