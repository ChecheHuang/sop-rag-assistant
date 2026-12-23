import { splitByCitations } from '../lib/citations'
import type { Citation } from '../types'

type Props = {
  answer: string
  citations: Citation[]
  selected: number | null
  onSelect: (citation: Citation) => void
}

export function AnswerText({ answer, citations, selected, onSelect }: Props) {
  const byNumber = new Map(citations.map((c) => [c.number, c]))
  return (
    <div className="answer-text">
      {splitByCitations(answer).map((part, i) => {
        if (part.type === 'text') return <span key={i}>{part.text}</span>
        const citation = byNumber.get(part.number)
        // 串流中引用清單還沒到，先顯示成不能點的編號
        if (!citation) return <sup key={i} className="cite pending">{part.number}</sup>
        return (
          <button
            key={i}
            type="button"
            className={`cite${selected === part.number ? ' active' : ''}`}
            title={`${citation.filename}・${citation.location}`}
            onClick={() => onSelect(citation)}
          >
            {part.number}
          </button>
        )
      })}
    </div>
  )
}
