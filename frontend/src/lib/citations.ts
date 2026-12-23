export type AnswerPart = { type: 'text'; text: string } | { type: 'cite'; number: number }

// 與後端 domain/prompting.py 的 CITATION_PATTERN 相同：[1]、[1, 3]、[1，3]、[1、3]
const CITATION = /\[(\d+(?:\s*[,，、]\s*\d+)*)\]/g

/** 把回答切成文字與引用編號，讓 [n] 可以畫成可點擊的標記。 */
export const splitByCitations = (answer: string): AnswerPart[] => {
  const matches = [...answer.matchAll(CITATION)]
  const { parts, end } = matches.reduce<{ parts: AnswerPart[]; end: number }>(
    (acc, match) => {
      const start = match.index ?? 0
      const numbers = match[1].split(/\s*[,，、]\s*/).map(Number)
      return {
        parts: [
          ...acc.parts,
          ...(start > acc.end ? [{ type: 'text' as const, text: answer.slice(acc.end, start) }] : []),
          ...numbers.map((number) => ({ type: 'cite' as const, number })),
        ],
        end: start + match[0].length,
      }
    },
    { parts: [], end: 0 },
  )
  return end < answer.length ? [...parts, { type: 'text', text: answer.slice(end) }] : parts
}

/** 模型常用 Markdown 粗體標重點；切段在 lib/faithfulness.ts 的 answerRuns（要跟沒依據的句子一起切） */
export const BOLD = /\*\*(?=\S)([^\n]+?)\*\*/
