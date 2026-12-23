import { useEffect, useState } from 'react'
import { askQuestion, deleteDocument, listDocuments, uploadDocument } from './api'
import { ChatPanel } from './components/ChatPanel'
import { DocumentPanel } from './components/DocumentPanel'
import { SourcePanel } from './components/SourcePanel'
import type { AnswerEvent, Citation, DocumentInfo, Mode, Turn } from './types'

// 純函式：把一個串流事件套用到該輪問答上
const applyEvent = (turn: Turn, event: AnswerEvent): Turn => {
  if (event.type === 'delta') return { ...turn, answer: turn.answer + event.text }
  if (event.type === 'tool') return { ...turn, steps: [...turn.steps, event.step] }
  if (event.type === 'citations') return { ...turn, citations: event.citations, status: 'done' }
  return { ...turn, status: 'error', error: event.message }
}

export default function App() {
  const [documents, setDocuments] = useState<DocumentInfo[]>([])
  const [loadError, setLoadError] = useState<string | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [selected, setSelected] = useState<{ turnId: number; citation: Citation } | null>(null)

  const refreshDocuments = async () => {
    try {
      setDocuments(await listDocuments())
      setLoadError(null)
    } catch (error) {
      setLoadError(`無法連線後端：${(error as Error).message}`)
    }
  }

  useEffect(() => {
    // 元件卸載（或 StrictMode 重跑 effect）後才回來的結果直接丟掉，不再 setState
    let isCancelled = false
    ;(async () => {
      try {
        const docs = await listDocuments()
        if (isCancelled) return
        setDocuments(docs)
        setLoadError(null)
      } catch (error) {
        if (isCancelled) return
        setLoadError(`無法連線後端：${(error as Error).message}`)
      }
    })()
    return () => {
      isCancelled = true
    }
  }, [])

  const updateTurn = (id: number, update: (turn: Turn) => Turn) =>
    setTurns((current) => current.map((turn) => (turn.id === id ? update(turn) : turn)))

  const ask = async ({ mode, question }: { mode: Mode; question: string }) => {
    const id = Date.now()
    setTurns((current) => [...current, { id, question, answer: '', steps: [], citations: [], status: 'streaming' }])
    try {
      await askQuestion({ mode, question, onEvent: (event) => updateTurn(id, (turn) => applyEvent(turn, event)) })
      // 串流意外中斷、沒收到 citations 時也要結束「回答中」狀態
      updateTurn(id, (turn) => (turn.status === 'streaming' ? { ...turn, status: 'done' } : turn))
    } catch (error) {
      updateTurn(id, (turn) => ({ ...turn, status: 'error', error: (error as Error).message }))
    }
  }

  const isAsking = turns.some((turn) => turn.status === 'streaming')

  return (
    <div className="layout">
      <DocumentPanel
        documents={documents}
        onUpload={async (file) => {
          await uploadDocument(file)
          await refreshDocuments()
        }}
        onDelete={async (doc) => {
          await deleteDocument(doc.id)
          await refreshDocuments()
        }}
      />
      <div className="center">
        {loadError && <p className="banner">{loadError}</p>}
        <ChatPanel
          turns={turns}
          isAsking={isAsking}
          hasDocuments={documents.length > 0}
          selected={selected && { turnId: selected.turnId, number: selected.citation.number }}
          onAsk={ask}
          onSelect={(turnId, citation) => setSelected({ turnId, citation })}
        />
      </div>
      <SourcePanel citation={selected?.citation ?? null} onClose={() => setSelected(null)} />
    </div>
  )
}
