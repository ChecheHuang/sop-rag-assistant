import { useEffect, useState } from 'react'
import {
  askQuestion,
  clearToken,
  createWorkOrder,
  currentUser,
  deleteDocument,
  hasToken,
  listDocuments,
  login,
  loginWithMicrosoft,
  entraNonce,
  UNAUTHORIZED_EVENT,
  uploadDocument,
} from './api'
import { ChatPanel } from './components/ChatPanel'
import { DocumentPanel } from './components/DocumentPanel'
import { LoginPanel } from './components/LoginPanel'
import { SourcePanel } from './components/SourcePanel'
import { clearMicrosoftSession, signInWithMicrosoft } from './entra'
import { UsagePanel } from './components/UsagePanel'
import { historyFor } from './lib/conversation'
import { applyEvent, failStream, finishStream, isCreatingOrder, setConfirmation } from './lib/turns'
import type { Citation, Confirmation, DocumentInfo, Mode, Turn, User } from './types'

type DraftTarget = { turnId: number; stepIndex: number }

export default function App() {
  // undefined：還在確認之前的登入有沒有效；null：沒登入
  const [user, setUser] = useState<User | null | undefined>(hasToken() ? undefined : null)
  const [documents, setDocuments] = useState<DocumentInfo[]>([])
  const [isUsageOpen, setIsUsageOpen] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [selected, setSelected] = useState<{
    turnId: number
    citation: Citation
  } | null>(null)

  // 換人登入時，上一個人問到的內容不能留在畫面上（可能是新的角色看不到的文件）
  const enter = (nextUser: User | null) => {
    setUser(nextUser)
    setDocuments([])
    setTurns([])
    setSelected(null)
    setIsUsageOpen(false)
    setLoadError(null)
  }

  const refreshDocuments = async () => {
    try {
      setDocuments(await listDocuments())
      setLoadError(null)
    } catch (error) {
      setLoadError(`無法連線後端：${(error as Error).message}`)
    }
  }

  useEffect(() => {
    if (user !== undefined) return
    // 元件卸載（或 StrictMode 重跑 effect）後才回來的結果直接丟掉，不再 setState
    let isCancelled = false
    ;(async () => {
      try {
        const restored = await currentUser()
        if (!isCancelled) setUser(restored)
      } catch {
        // token 失效或後端連不上：回登入畫面，登入時會顯示實際的錯誤
        if (!isCancelled) setUser(null)
      }
    })()
    return () => {
      isCancelled = true
    }
  }, [user])

  useEffect(() => {
    if (!user) return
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
  }, [user])

  useEffect(() => {
    const backToLogin = () => enter(null)
    window.addEventListener(UNAUTHORIZED_EVENT, backToLogin)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, backToLogin)
  }, [])

  const updateTurn = (id: number, update: (turn: Turn) => Turn) =>
    setTurns((current) => current.map((turn) => (turn.id === id ? update(turn) : turn)))

  const ask = async ({ mode, question }: { mode: Mode; question: string }) => {
    const id = Date.now()
    // 在加上這一輪之前取：前幾輪才是這一題的前文
    const history = historyFor(turns)
    setTurns((current) => [
      ...current,
      {
        id,
        question,
        answer: '',
        steps: [],
        citations: [],
        status: 'streaming',
      },
    ])
    try {
      await askQuestion({
        mode,
        question,
        history,
        onEvent: (event) => updateTurn(id, (turn) => applyEvent(turn, event)),
      })
      updateTurn(id, finishStream)
    } catch (error) {
      updateTurn(id, (turn) => failStream({ turn, message: (error as Error).message }))
    }
  }

  const confirmDraft = ({ turnId, stepIndex }: DraftTarget, confirmation: Confirmation) =>
    updateTurn(turnId, (turn) => setConfirmation({ turn, stepIndex, confirmation }))

  const openWorkOrder = async (target: DraftTarget) => {
    const draft = turns.find((turn) => turn.id === target.turnId)?.steps[target.stepIndex]?.proposal
    if (!draft) return
    confirmDraft(target, { state: 'creating' })
    try {
      const { order_no: orderNo } = await createWorkOrder(draft)
      confirmDraft(target, { state: 'created', orderNo })
    } catch (error) {
      confirmDraft(target, {
        state: 'failed',
        message: (error as Error).message,
      })
    }
  }

  if (user === undefined) return <p className="loading">載入中…</p>
  if (user === null)
    return (
      <LoginPanel
        onLogin={async (credentials) => enter(await login(credentials))}
        onMicrosoftLogin={async (client) => {
          const idToken = await signInWithMicrosoft({ ...client, nonce: await entraNonce() })
          enter(await loginWithMicrosoft(idToken))
        }}
      />
    )

  const isAsking = turns.some((turn) => turn.status === 'streaming')

  return (
    <div className="layout">
      <DocumentPanel
        user={user}
        documents={documents}
        isUsageOpen={isUsageOpen}
        onToggleUsage={() => setIsUsageOpen((isOpen) => !isOpen)}
        onLogout={async () => {
          clearToken()
          enter(null)
          await clearMicrosoftSession()
        }}
        onUpload={async (upload) => {
          await uploadDocument(upload)
          await refreshDocuments()
        }}
        onDelete={async (doc) => {
          await deleteDocument(doc.id)
          await refreshDocuments()
        }}
      />
      {isUsageOpen ? (
        <UsagePanel />
      ) : (
        <>
          <div className="center">
            {loadError && <p className="banner">{loadError}</p>}
            <ChatPanel
              turns={turns}
              isAsking={isAsking}
              canStartOver={!isAsking && !isCreatingOrder(turns)}
              hasDocuments={documents.length > 0}
              selected={
                selected && {
                  turnId: selected.turnId,
                  number: selected.citation.number,
                }
              }
              onAsk={ask}
              onNewConversation={() => {
                setTurns([])
                setSelected(null)
              }}
              onSelect={(turnId, citation) => setSelected({ turnId, citation })}
              onConfirmDraft={openWorkOrder}
              onCancelDraft={(target) => confirmDraft(target, { state: 'cancelled' })}
            />
          </div>
          <SourcePanel citation={selected?.citation ?? null} onClose={() => setSelected(null)} />
        </>
      )}
    </div>
  )
}
