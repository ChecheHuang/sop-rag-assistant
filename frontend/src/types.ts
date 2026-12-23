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

export type AnswerEvent =
  | { type: 'delta'; text: string }
  | { type: 'tool'; step: ToolStep }
  | { type: 'citations'; citations: Citation[] }
  | { type: 'error'; message: string }

export type Turn = {
  id: number
  question: string
  answer: string
  steps: ToolStep[]
  citations: Citation[]
  status: 'streaming' | 'done' | 'error'
  error?: string
}
