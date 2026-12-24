export type User = {
  username: string
  display_name: string
  role: string
  role_label: string
  /** 後端依角色算出來的權限；只用來決定畫面要不要顯示操作，真正的把關在後端 */
  permissions: string[]
}

export type DocumentInfo = {
  id: number
  filename: string
  format: string
  uploaded_at: string
  chunk_count: number
  /** 限定可看的角色；null 代表所有登入者 */
  allowed_roles: string[] | null
}

export type Citation = {
  number: number
  chunk_id: number
  document_id: number
  filename: string
  location: string
  source: Record<string, unknown>
  content: string
}

/** ask：檢索後回答；agent：模型自己決定要查文件、查維修單還是準備開單 */
export type Mode = 'ask' | 'agent'

/** 助理準備好、等使用者確認的維修單 */
export type WorkOrderDraft = {
  machine_id: string
  description: string
  priority: string
}

export type WorkOrder = WorkOrderDraft & { order_no: string }

/** 草稿的處理進度：等確認 → 送出中 → 已建立／已取消／失敗（失敗可以再試） */
export type Confirmation =
  | { state: 'pending' }
  | { state: 'creating' }
  | { state: 'created'; orderNo: string }
  | { state: 'cancelled' }
  | { state: 'failed'; message: string }

export type ToolStep = {
  name: string
  arguments: Record<string, unknown>
  summary: string
  isError: boolean
  proposal: WorkOrderDraft | null
  /** 只有帶草稿的步驟才有 */
  confirmation?: Confirmation
}

/** 沒依據的句子：原文、引用編號，以及在回答裡的位置（UTF-16 單位，可以直接拿來切字串） */
export type UnsupportedSentence = { text: string; cited: number[]; start: number; end: number }

/** 回答送完後逐句檢查依據的進度與結果；拒答與助理模式不檢查，所以沒有這個欄位 */
export type Faithfulness =
  | { state: 'checking' }
  | { state: 'checked'; sentences: number; unsupported: UnsupportedSentence[] }
  | { state: 'failed'; message: string }

export type AnswerEvent =
  | { type: 'delta'; text: string }
  /** 有之前的對話時，追問改寫成、實際拿去檢索的問題 */
  | { type: 'rewritten'; question: string }
  | { type: 'tool'; step: ToolStep }
  | { type: 'citations'; citations: Citation[] }
  | { type: 'faithfulness'; faithfulness: Faithfulness }
  | { type: 'error'; message: string }

/** 送給後端的前幾輪對話；後端不存對話，追問要看的前文每次都由前端帶 */
export type HistoryTurn = { question: string; answer: string }

export type Turn = {
  id: number
  question: string
  /** 追問改寫後實際拿去檢索的問題；單輪問答與助理模式沒有 */
  rewrittenQuestion?: string
  answer: string
  steps: ToolStep[]
  citations: Citation[]
  /** incomplete：串流結束了卻沒收到 citations（連線中途斷掉），回答可能只有一半 */
  status: 'streaming' | 'done' | 'incomplete' | 'error'
  error?: string
  faithfulness?: Faithfulness
}

/** 一次問答的紀錄；token 供應商沒回報時是 null */
export type AskLog = {
  asked_at: string
  username: string
  role_label: string
  mode: Mode
  provider: string
  model: string
  question: string
  status: 'answered' | 'not_found' | 'error'
  error: string | null
  total_ms: number
  first_text_ms: number | null
  llm_calls: number
  tools: { name: string; is_error: boolean }[]
  input_tokens: number | null
  output_tokens: number | null
  rewritten_question: string | null
  /** 沒有檢查時是 null；檢查失敗時 sentences、unsupported 是 null */
  faithfulness: {
    status: 'checked' | 'failed'
    sentences: number | null
    unsupported: number | null
    ms: number
    input_tokens: number | null
    output_tokens: number | null
    error: string | null
  } | null
}

export type AskLogPage = { total: number; items: AskLog[] }

export type UsageSummary = {
  total: number
  not_found: number
  errors: number
  p50_ms: number | null
  p95_ms: number | null
  average_input_tokens: number | null
  average_output_tokens: number | null
  tools: { name: string; calls: number; errors: number }[]
  daily: { day: string; count: number }[]
}

/** GET /auth/config：沒設定 Entra 時 enabled 是 false，登入畫面不顯示 Microsoft 登入 */
export type EntraSettings =
  | { enabled: true; client_id: string; authority: string }
  | { enabled: false; client_id: null; authority: null }

export type AuthConfig = { entra: EntraSettings }
