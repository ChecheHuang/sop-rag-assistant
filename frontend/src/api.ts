import { parseSseBuffer, toAnswerEvent } from './lib/sse'
import type { AnswerEvent, DocumentInfo, Mode } from './types'

const BASE = '/api'

// FastAPI 的錯誤：自己丟的 HTTPException 是字串，欄位驗證失敗是陣列
const errorMessage = async (response: Response): Promise<string> => {
  const body = await response.json().catch(() => null)
  const detail = body?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((d) => d.msg).join('；')
  return `請求失敗（HTTP ${response.status}）`
}

const request = async (path: string, init?: RequestInit): Promise<Response> => {
  const response = await fetch(`${BASE}${path}`, init)
  if (!response.ok) throw new Error(await errorMessage(response))
  return response
}

export const listDocuments = async (): Promise<DocumentInfo[]> => (await request('/documents')).json()

export const uploadDocument = async (file: File): Promise<DocumentInfo> => {
  const form = new FormData()
  form.append('file', file)
  return (await request('/documents', { method: 'POST', body: form })).json()
}

export const deleteDocument = async (id: number): Promise<void> => {
  await request(`/documents/${id}`, { method: 'DELETE' })
}

/** EventSource 只能 GET，問題要用 POST 送，所以自己讀 fetch 的串流再切 SSE 事件。 */
export const askQuestion = async ({
  mode,
  question,
  onEvent,
  signal,
}: {
  mode: Mode
  question: string
  onEvent: (event: AnswerEvent) => void
  signal?: AbortSignal
}): Promise<void> => {
  const response = await request(mode === 'agent' ? '/agent' : '/ask', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question }),
    signal,
  })
  if (!response.body) throw new Error('瀏覽器不支援串流回應')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  const readAll = async (buffer: string): Promise<void> => {
    const { done, value } = await reader.read()
    const { events, rest } = parseSseBuffer(done ? `${buffer}\n\n` : buffer + value)
    events.map(toAnswerEvent).forEach((event) => event && onEvent(event))
    if (!done) await readAll(rest)
  }
  await readAll('')
}
