import { useEffect, useRef, useState } from 'react'
import { describeFaithfulness } from '../lib/faithfulness'
import { describeStep } from '../lib/steps'
import type { Citation, Mode, Turn } from '../types'
import { AnswerText } from './AnswerText'
import { DraftCard } from './DraftCard'

const MODES: Record<Mode, { label: string; hint: string; examples: string[] }> = {
  ask: {
    label: '問答',
    hint: '用自然語言提問，回答只根據已上傳的文件，每句都附上來源；文件裡沒有的會直接說找不到。可以接著追問（例如「那另一個料號呢？」），按「新對話」重新開始。',
    examples: ['不良品要在多久內移到隔離區？', 'PN-2002-B 的檢驗標準是什麼？', '新人報到要帶哪些證件？'],
  },
  agent: {
    label: '助理',
    hint: '除了查文件，還能查設備維修單、準備維修單草稿（你按確認才會開單）；它自己決定要用哪些工具，每一步都會列出來。',
    examples: [
      'CNC-A01 現在有沒有還沒處理完的維修單？',
      'CNC-A02 主軸有異音，依規定要怎麼處理？處理完幫我開維修單',
      'PRS-C12 的維修單處理到哪了？',
    ],
  },
}

type Props = {
  turns: Turn[]
  isAsking: boolean
  /** 回答中或正在送出開單時不能開新對話 */
  canStartOver: boolean
  hasDocuments: boolean
  selected: { turnId: number; number: number } | null
  onAsk: (request: { mode: Mode; question: string }) => void
  /** 清掉畫面上的對話；下一題就不帶歷史 */
  onNewConversation: () => void
  onSelect: (turnId: number, citation: Citation) => void
  onConfirmDraft: (target: { turnId: number; stepIndex: number }) => void
  onCancelDraft: (target: { turnId: number; stepIndex: number }) => void
}

export function ChatPanel({
  turns,
  isAsking,
  canStartOver,
  hasDocuments,
  selected,
  onAsk,
  onNewConversation,
  onSelect,
  onConfirmDraft,
  onCancelDraft,
}: Props) {
  const [question, setQuestion] = useState('')
  const [mode, setMode] = useState<Mode>('ask')
  const endRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const lastAnswer = turns.at(-1)?.answer

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: 'end' })
  }, [turns.length, lastAnswer])

  const submit = (text: string) => {
    const trimmed = text.trim()
    if (!trimmed || isAsking) return
    onAsk({ mode, question: trimmed })
    setQuestion('')
  }

  return (
    <main className="panel chat">
      <div className="turns">
        {turns.length === 0 && (
          <div className="welcome">
            <h1>SOP 文件問答助理</h1>
            <p>{MODES[mode].hint}</p>
            {hasDocuments && (
              <div className="examples">
                {MODES[mode].examples.map((example) => (
                  <button key={example} type="button" onClick={() => submit(example)}>
                    {example}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        {turns.map((turn) => (
          <article key={turn.id} className="turn">
            <p className="question">{turn.question}</p>
            {turn.rewrittenQuestion && (
              <p className="rewritten" title="追問會先改寫成完整的問題，再拿去搜尋文件">
                以「{turn.rewrittenQuestion}」搜尋文件
              </p>
            )}
            <div className={`answer ${turn.status}`}>
              {turn.steps.length > 0 && (
                <ol className="steps">
                  {turn.steps.map((step, i) => (
                    <li key={i} className={step.isError ? 'failed' : undefined}>
                      <span className="action">{describeStep(step)}</span>
                      <span className="result">{step.summary}</span>
                    </li>
                  ))}
                </ol>
              )}
              {turn.answer === '' && turn.status === 'streaming' ? (
                <span className="thinking">{turn.steps.length > 0 ? '整理回答中…' : '查找文件中…'}</span>
              ) : (
                <AnswerText
                  answer={turn.answer}
                  citations={turn.citations}
                  selected={selected?.turnId === turn.id ? selected.number : null}
                  onSelect={(citation) => onSelect(turn.id, citation)}
                  unsupported={
                    turn.faithfulness?.state === 'checked' ? turn.faithfulness.unsupported.map((s) => s.text) : []
                  }
                />
              )}
              {turn.steps.map(
                (step, stepIndex) =>
                  step.proposal &&
                  step.confirmation && (
                    <DraftCard
                      key={stepIndex}
                      draft={step.proposal}
                      confirmation={step.confirmation}
                      onConfirm={() => onConfirmDraft({ turnId: turn.id, stepIndex })}
                      onCancel={() => onCancelDraft({ turnId: turn.id, stepIndex })}
                    />
                  ),
              )}
              {turn.error && <p className="error">{turn.error}</p>}
              {turn.faithfulness && (
                <p
                  className={`faithfulness ${turn.faithfulness.state}${
                    turn.faithfulness.state === 'checked' && turn.faithfulness.unsupported.length > 0 ? ' flagged' : ''
                  }`}
                  role="status"
                >
                  {describeFaithfulness(turn.faithfulness)}
                </p>
              )}
              {turn.citations.length > 0 && (
                <ol className="sources">
                  {turn.citations.map((c) => (
                    <li key={c.number}>
                      <button type="button" onClick={() => onSelect(turn.id, c)}>
                        <span className="cite">{c.number}</span>
                        {c.filename}
                        {c.location && <span className="location">・{c.location}</span>}
                      </button>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </article>
        ))}
        <div ref={endRef} />
      </div>

      <form
        className="ask"
        onSubmit={(e) => {
          e.preventDefault()
          submit(question)
        }}
      >
        <div className="ask-toolbar">
          <div className="modes" role="radiogroup" aria-label="模式">
            {(Object.keys(MODES) as Mode[]).map((key) => (
              <button
                key={key}
                type="button"
                role="radio"
                aria-checked={mode === key}
                className={mode === key ? 'active' : undefined}
                disabled={isAsking}
                onClick={() => setMode(key)}
              >
                {MODES[key].label}
              </button>
            ))}
          </div>
          {turns.length > 0 && (
            <button
              type="button"
              className="new-conversation"
              disabled={!canStartOver}
              onClick={() => {
                onNewConversation()
                // 按鈕清掉對話後就消失了，焦點移到輸入框，鍵盤使用者不會掉回頁首
                inputRef.current?.focus()
              }}
            >
              新對話
            </button>
          )}
        </div>
        <div className="compose">
          <textarea
            ref={inputRef}
            value={question}
            placeholder={hasDocuments ? '輸入問題，Enter 送出、Shift+Enter 換行' : '請先上傳文件'}
            aria-label="問題"
            rows={2}
            maxLength={1000}
            disabled={!hasDocuments}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              // 中文輸入法選字時按 Enter 不能送出
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                submit(question)
              }
            }}
          />
          <button type="submit" disabled={!hasDocuments || isAsking || !question.trim()}>
            {isAsking ? '回答中…' : '送出'}
          </button>
        </div>
      </form>
    </main>
  )
}
