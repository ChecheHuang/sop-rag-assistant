type Span = { start: number; end: number }

/** 一段要照原樣顯示的文字（可能有多行），或一個清單項目的內容；unsupported 已換算成這段文字裡的位置 */
export type AnswerSlice = { text: string; unsupported: Span[] }

export type AnswerBlock =
  | ({ type: 'text' } & AnswerSlice)
  | { type: 'list'; isOrdered: boolean; start: number; items: AnswerSlice[] }

type Line = { start: number; end: number; text: string }
type Segment = { type: 'text'; lines: Line[] } | { type: 'list'; isOrdered: boolean; start: number; items: Span[] }

// 「* 」「- 」「1. 」開頭、後面有字的行是清單項目（前面可以縮排）；跟後端 domain/faithfulness.py 的
// _UNORDERED_ITEM／_ORDERED_ITEM 一樣。編號限 1～3 位，「2024. 年度報告」不是清單；串流中剛出現、
// 後面還沒有字的「* 」也先不當項目，免得畫出空的項目。縮排的子項目不另外做巢狀，攤平在同一個清單裡
const LIST_ITEM = /^[ \t]*(?:[*-]|([0-9]{1,3})\.)[ \t]+(?=\S)/
// 整行只有 *、-、空白的是分隔線（「* * *」），不是項目
const RULE = /^[ \t*-]+\s*$/
const FENCE = '```'

// Windows 換行（\r\n）的 \r 不算在行裡，項目內容不會多一個 \r
const toLines = (answer: string): Line[] =>
  answer.split('\n').reduce<{ lines: Line[]; next: number }>(
    ({ lines, next }, raw) => {
      const text = raw.endsWith('\r') ? raw.slice(0, -1) : raw
      return { lines: [...lines, { start: next, end: next + text.length, text }], next: next + raw.length + 1 }
    },
    { lines: [], next: 0 },
  ).lines

const isBlank = (line: Line) => line.text.trim() === ''

const appendText = (segments: Segment[], line: Line): Segment[] => {
  const last = segments[segments.length - 1]
  if (last?.type === 'text') return [...segments.slice(0, -1), { ...last, lines: [...last.lines, line] }]
  return [...segments, { type: 'text', lines: [line] }]
}

const addLine = (segments: Segment[], line: Line): Segment[] => {
  const last = segments[segments.length - 1]
  const match = RULE.test(line.text) ? null : LIST_ITEM.exec(line.text)
  if (!match) return appendText(segments, line)
  const isOrdered = match[1] !== undefined
  const item = { start: line.start + match[0].length, end: line.end }
  if (last?.type === 'list' && last.isOrdered === isOrdered)
    return [...segments.slice(0, -1), { ...last, items: [...last.items, item] }]
  return [...segments, { type: 'list', isOrdered, start: isOrdered ? Number(match[1]) : 1, items: [item] }]
}

type Parsing = { segments: Segment[]; isInFence: boolean }

/** 程式碼圍欄裡（含開、關圍欄的那兩行）都當文字，裡面的「- 」不畫成清單 */
const addLineOutsideCode = ({ segments, isInFence }: Parsing, line: Line): Parsing => {
  const isFence = line.text.trimStart().startsWith(FENCE)
  if (isInFence || isFence) return { segments: appendText(segments, line), isInFence: isInFence !== isFence }
  return { segments: addLine(segments, line), isInFence }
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
    .reduce(addLineOutsideCode, { segments: [], isInFence: false })
    .segments.map(trimBlankLines)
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
