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

export type AnswerEvent =
  | { type: 'delta'; text: string }
  | { type: 'citations'; citations: Citation[] }
  | { type: 'error'; message: string }

export type Turn = {
  id: number
  question: string
  answer: string
  citations: Citation[]
  status: 'streaming' | 'done' | 'error'
  error?: string
}
