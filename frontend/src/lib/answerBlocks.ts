type Span = { start: number; end: number }

/** 一段要照原樣顯示的文字（可能有多行），或一個清單項目的內容；unsupported 已換算成這段文字裡的位置 */
export type AnswerSlice = { text: string; unsupported: Span[] }

export type AnswerBlock =
  | ({ type: 'text' } & AnswerSlice)
  | { type: 'list'; isOrdered: boolean; start: number; items: AnswerSlice[] }

type Line = { start: number; end: number; text: string }
type Segment = { type: 'text'; lines: Line[] } | { type: 'list'; isOrdered: boolean; start: number; items: Span[] }

// 「* 」「- 」「1. 」開頭的行是清單項目（前面可以縮排）；跟後端 domain/faithfulness.py 的 _LIST_ITEM 一樣。
// 縮排的子項目不另外做巢狀，攤平在同一個清單裡
const LIST_ITEM = /^[ \t]*(?:[*-]|(\d+)\.)[ \t]+/

const toLines = (answer: string): Line[] =>
  answer.split('\n').reduce<Line[]>((lines, text) => {
    const start = lines.length ? lines[lines.length - 1].end + 1 : 0
    return [...lines, { start, end: start + text.length, text }]
  }, [])

const isBlank = (line: Line) => line.text.trim() === ''

const addLine = (segments: Segment[], line: Line): Segment[] => {
  const last = segments[segments.length - 1]
  const match = LIST_ITEM.exec(line.text)
  if (!match) {
    if (last?.type === 'text') return [...segments.slice(0, -1), { ...last, lines: [...last.lines, line] }]
    return [...segments, { type: 'text', lines: [line] }]
  }
  const isOrdered = match[1] !== undefined
  const item = { start: line.start + match[0].length, end: line.end }
  if (last?.type === 'list' && last.isOrdered === isOrdered)
    return [...segments.slice(0, -1), { ...last, items: [...last.items, item] }]
  return [...segments, { type: 'list', isOrdered, start: isOrdered ? Number(match[1]) : 1, items: [item] }]
}

/** 清單前後的空白行交給清單的邊距；只剩空白行的文字段拿掉之後，項目之間空一行的同一個清單要接回來 */
const trimBlankLines = (segment: Segment): Segment | null => {
  if (segment.type === 'list') return segment
  const first = segment.lines.findIndex((line) => !isBlank(line))
  if (first < 0) return null
  const last = segment.lines.findLastIndex((line) => !isBlank(line))
  return { type: 'text', lines: segment.lines.slice(first, last + 1) }
}

const mergeLists = (segments: Segment[], segment: Segment): Segment[] => {
  const last = segments[segments.length - 1]
  if (segment.type === 'list' && last?.type === 'list' && last.isOrdered === segment.isOrdered)
    return [...segments.slice(0, -1), { ...last, items: [...last.items, ...segment.items] }]
  return [...segments, segment]
}

const sliceOf = ({ answer, span, unsupported }: { answer: string; span: Span; unsupported: Span[] }): AnswerSlice => ({
  text: answer.slice(span.start, span.end),
  // 沒依據的句子範圍包含條列符號，這裡只留落在內容裡的部分
  unsupported: unsupported
    .map((r) => ({ start: Math.max(r.start, span.start) - span.start, end: Math.min(r.end, span.end) - span.start }))
    .filter((r) => r.start < r.end),
})

/**
 * 把回答切成文字段與清單，讓「* 」「- 」「1. 」開頭的行畫成 <ul>／<ol>。
 *
 * 只認清單，其他 Markdown（標題、表格）照原文顯示。每一段帶著換算好的沒依據範圍，交給 answerRuns 再切粗體與標示。
 */
export const answerBlocks = ({ answer, unsupported }: { answer: string; unsupported: Span[] }): AnswerBlock[] => {
  // 跟 answerRuns 一樣：超出回答範圍的位置直接略過，不要裁成一小段標錯字
  const ranges = unsupported.filter((r) => 0 <= r.start && r.start < r.end && r.end <= answer.length)
  return toLines(answer)
    .reduce(addLine, [])
    .map(trimBlankLines)
    .filter((segment) => segment !== null)
    .reduce(mergeLists, [])
    .map((segment) => {
      if (segment.type === 'list')
        return {
          ...segment,
          items: segment.items.map((span) => sliceOf({ answer, span, unsupported: ranges })),
        }
      const span = { start: segment.lines[0].start, end: segment.lines[segment.lines.length - 1].end }
      return { type: 'text' as const, ...sliceOf({ answer, span, unsupported: ranges }) }
    })
}
