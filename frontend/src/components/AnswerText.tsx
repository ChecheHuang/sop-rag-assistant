import { answerBlocks, type AnswerSlice } from '../lib/answerBlocks'
import { splitByCitations, type AnswerPart } from '../lib/citations'
import { answerRuns } from '../lib/faithfulness'
import type { Citation } from '../types'

type Props = {
  answer: string
  citations: Citation[]
  selected: number | null
  onSelect: (citation: Citation) => void
  /** 忠實度檢查認為在引用片段中找不到依據的句子位置（UTF-16 單位） */
  unsupported: { start: number; end: number }[]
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

  const renderSlice = (slice: AnswerSlice) =>
    answerRuns({ answer: slice.text, unsupported: slice.unsupported }).map((run, i) => {
      const Tag = run.isBold ? 'strong' : 'span'
      const content = <Tag>{splitByCitations(run.text).map(renderPart)}</Tag>
      if (!run.isUnsupported) return <span key={i}>{content}</span>
      return (
        <span key={i} className="unsupported" title={UNSUPPORTED_HINT}>
          {content}
          {run.endsUnsupported && <span className="visually-hidden">（{UNSUPPORTED_HINT}）</span>}
        </span>
      )
    })

  return (
    <div className="answer-text">
      {answerBlocks({ answer, unsupported }).map((block, i) => {
        if (block.type === 'text') return <div key={i}>{renderSlice(block)}</div>
        const items = block.items.map((item, j) => <li key={j}>{renderSlice(item)}</li>)
        if (!block.isOrdered) return <ul key={i}>{items}</ul>
        return (
          <ol key={i} start={block.start}>
            {items}
          </ol>
        )
      })}
    </div>
  )
}
