import { parseAnswer, type AnswerPart } from '../lib/citations'
import type { Citation } from '../types'

type Props = {
  answer: string
  citations: Citation[]
  selected: number | null
  onSelect: (citation: Citation) => void
}

export function AnswerText({ answer, citations, selected, onSelect }: Props) {
  const byNumber = new Map(citations.map((c) => [c.number, c]))

  const renderPart = (part: AnswerPart, key: number) => {
    if (part.type === 'text') return <span key={key}>{part.text}</span>
    const citation = byNumber.get(part.number)
    // 串流中引用清單還沒到，先顯示成不能點的編號
    if (!citation) return <sup key={key} className="cite pending">{part.number}</sup>
    return (
      <button
        key={key}
        type="button"
        className={`cite${selected === part.number ? ' active' : ''}`}
        title={`${citation.filename}・${citation.location}`}
        onClick={() => onSelect(citation)}
      >
        {part.number}
      </button>
    )
  }

  return (
    <div className="answer-text">
      {parseAnswer(answer).map((segment, i) => {
        const Tag = segment.isBold ? 'strong' : 'span'
        return <Tag key={i}>{segment.parts.map(renderPart)}</Tag>
      })}
    </div>
  )
}
