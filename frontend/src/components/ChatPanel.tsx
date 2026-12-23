import { useEffect, useRef, useState } from 'react'
import type { Citation, Turn } from '../types'
import { AnswerText } from './AnswerText'

const EXAMPLES = ['不良品要在多久內移到隔離區？', 'PN-2002-B 的檢驗標準是什麼？', '新人報到要帶哪些證件？']

type Props = {
  turns: Turn[]
  isAsking: boolean
  hasDocuments: boolean
  selected: { turnId: number; number: number } | null
  onAsk: (question: string) => void
  onSelect: (turnId: number, citation: Citation) => void
}

export function ChatPanel({ turns, isAsking, hasDocuments, selected, onAsk, onSelect }: Props) {
  const [question, setQuestion] = useState('')
  const endRef = useRef<HTMLDivElement>(null)
  const lastAnswer = turns.at(-1)?.answer

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: 'end' })
  }, [turns.length, lastAnswer])

  const submit = (text: string) => {
    const trimmed = text.trim()
    if (!trimmed || isAsking) return
    onAsk(trimmed)
    setQuestion('')
  }

  return (
    <main className="panel chat">
      <div className="turns">
        {turns.length === 0 && (
          <div className="welcome">
            <h1>SOP 文件問答助理</h1>
            <p>用自然語言提問，回答只根據已上傳的文件，每句都附上來源；文件裡沒有的會直接說找不到。</p>
            {hasDocuments && (
              <div className="examples">
                {EXAMPLES.map((example) => (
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
            <div className={`answer ${turn.status}`}>
              {turn.answer === '' && turn.status === 'streaming' ? (
                <span className="thinking">查找文件中…</span>
              ) : (
                <AnswerText
                  answer={turn.answer}
                  citations={turn.citations}
                  selected={selected?.turnId === turn.id ? selected.number : null}
                  onSelect={(citation) => onSelect(turn.id, citation)}
                />
              )}
              {turn.error && <p className="error">{turn.error}</p>}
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
        <textarea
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
      </form>
    </main>
  )
}
