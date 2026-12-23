export type DocumentInfo = {
  id: number
  filename: string
  format: string
  uploaded_at: string
  chunk_count: number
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

/** ask：檢索後回答；agent：模型自己決定要查文件、查維修單還是開單 */
export type Mode = 'ask' | 'agent'

export type ToolStep = {
  name: string
  arguments: Record<string, unknown>
  summary: string
  isError: boolean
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
