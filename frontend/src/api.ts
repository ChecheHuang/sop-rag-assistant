import { parseSseBuffer, toAnswerEvent } from './lib/sse'
import type {
  AnswerEvent,
  AskLogPage,
  AuthConfig,
  DocumentInfo,
  HistoryTurn,
  Mode,
  UsageSummary,
  User,
  WorkOrder,
  WorkOrderDraft,
} from './types'

const BASE = '/api'
// 放 sessionStorage：重新整理不必重新登入，關掉分頁就失效
const TOKEN_KEY = 'sop-rag-token'
/** token 失效（過期、後端重啟換了金鑰）時發出，App 收到就回登入畫面 */
export const UNAUTHORIZED_EVENT = 'sop-rag:unauthorized'

export const hasToken = (): boolean => sessionStorage.getItem(TOKEN_KEY) !== null
export const clearToken = (): void => sessionStorage.removeItem(TOKEN_KEY)

// FastAPI 的錯誤：自己丟的 HTTPException 是字串，欄位驗證失敗是陣列
const errorMessage = async (response: Response): Promise<string> => {
  const body = await response.json().catch(() => null)
  const detail = body?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((d) => d.msg).join('；')
  return `請求失敗（HTTP ${response.status}）`
}

const request = async (path: string, init?: RequestInit): Promise<Response> => {
  const token = sessionStorage.getItem(TOKEN_KEY)
  const response = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      ...init?.headers,
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  })
  if (response.status === 401 && token) {
    clearToken()
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
  }
  if (!response.ok) throw new Error(await errorMessage(response))
  return response
}

const postJson = (path: string, body: unknown, signal?: AbortSignal): Promise<Response> =>
  request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })

export const login = async ({ username, password }: { username: string; password: string }): Promise<User> => {
  const { token, user } = await (await postJson('/auth/login', { username, password })).json()
  sessionStorage.setItem(TOKEN_KEY, token)
  return user
}

/** 換到本系統的 token 後，之後的請求跟帳密登入完全一樣 */
export const loginWithMicrosoft = async (idToken: string): Promise<User> => {
  const { token, user } = await (await postJson('/auth/entra', { id_token: idToken })).json()
  sessionStorage.setItem(TOKEN_KEY, token)
  return user
}

/** 一次性的 nonce，開 Microsoft 登入視窗時帶上 */
export const entraNonce = async (): Promise<string> => {
  const { nonce } = await (await request('/auth/entra/nonce')).json()
  return nonce
}

export const authConfig = async (): Promise<AuthConfig> => (await request('/auth/config')).json()

export const currentUser = async (): Promise<User> => (await request('/auth/me')).json()

export const listDocuments = async (): Promise<DocumentInfo[]> => (await request('/documents')).json()

export const uploadDocument = async ({
  file,
  allowedRoles,
}: {
  file: File
  allowedRoles: string[]
}): Promise<DocumentInfo> => {
  const form = new FormData()
  form.append('file', file)
  allowedRoles.forEach((role) => form.append('allowed_roles', role))
  return (await request('/documents', { method: 'POST', body: form })).json()
}

export const deleteDocument = async (id: number): Promise<void> => {
  await request(`/documents/${id}`, { method: 'DELETE' })
}

/** 使用者按下確認後才呼叫：維修單只有這裡會真的建立 */
export const createWorkOrder = async (draft: WorkOrderDraft): Promise<WorkOrder> =>
  (await postJson('/work-orders', draft)).json()

export const usageSummary = async (days: number): Promise<UsageSummary> =>
  (await request(`/ask-logs/summary?days=${days}`)).json()

export const listAskLogs = async ({ page, pageSize }: { page: number; pageSize: number }): Promise<AskLogPage> =>
  (await request(`/ask-logs?page=${page}&page_size=${pageSize}`)).json()

/** EventSource 只能 GET，問題要用 POST 送，所以自己讀 fetch 的串流再切 SSE 事件。 */
export const askQuestion = async ({
  mode,
  question,
  history,
  onEvent,
  signal,
}: {
  mode: Mode
  question: string
  history: HistoryTurn[]
  onEvent: (event: AnswerEvent) => void
  signal?: AbortSignal
}): Promise<void> => {
  const response = await postJson(mode === 'agent' ? '/agent' : '/ask', { question, history }, signal)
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
