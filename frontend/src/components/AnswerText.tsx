import { parseAnswer, type AnswerPart } from '../lib/citations'
import { markUnsupported } from '../lib/faithfulness'
import type { Citation } from '../types'

type Props = {
  answer: string
  citations: Citation[]
  selected: number | null
  onSelect: (citation: Citation) => void
  /** 忠實度檢查認為在引用片段中找不到依據的句子（原文） */
  unsupported: string[]
}

const UNSUPPORTED_HINT = '這句在引用片段中找不到依據'

export function AnswerText({ answer, citations, selected, onSelect, unsupported }: Props) {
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

  const renderText = (text: string) =>
    parseAnswer(text).map((segment, i) => {
      const Tag = segment.isBold ? 'strong' : 'span'
      return <Tag key={i}>{segment.parts.map(renderPart)}</Tag>
    })

  return (
    <div className="answer-text">
      {markUnsupported({ answer, unsupported }).map((marked, i) =>
        marked.isUnsupported ? (
          <span key={i} className="unsupported" title={UNSUPPORTED_HINT}>
            {renderText(marked.text)}
            <span className="visually-hidden">（{UNSUPPORTED_HINT}）</span>
          </span>
        ) : (
          <span key={i}>{renderText(marked.text)}</span>
        ),
      )}
    </div>
  )
}
