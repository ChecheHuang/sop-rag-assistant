import type { Faithfulness } from '../types'
import { BOLD } from './citations'

/** 回答裡的一段文字：粗體與否、是否落在忠實度檢查標出的句子裡 */
export type AnswerRun = {
  text: string
  isBold: boolean
  isUnsupported: boolean
  /** 這段是某個沒依據句子的最後一段：畫面在這裡補一次給螢幕閱讀器的說明 */
  endsUnsupported: boolean
}

type Range = { start: number; end: number }

const BOLD_ALL = new RegExp(BOLD.source, 'g')
const BOLD_MARKER_LENGTH = 2

const covers = ({ ranges, start, end }: { ranges: Range[]; start: number; end: number }): boolean =>
  ranges.some((range) => range.start <= start && end <= range.end)

/**
 * 把回答切成文字段落，同時標出粗體與沒依據的句子。
 *
 * 範圍是後端送來的位置（UTF-16 單位，跟 JavaScript 的字串索引一樣），直接切原文：同一句出現兩次時
 * 標得到對的那一次。粗體的 ** 先找出來、切段時丟掉，所以句子的邊界落在粗體中間也不會印出字面的 **。
 * 沒有範圍時，結果跟 parseAnswer 的粗體切法相同。
 */
export const answerRuns = ({ answer, unsupported }: { answer: string; unsupported: Range[] }): AnswerRun[] => {
  const bolds = [...answer.matchAll(BOLD_ALL)].map((m) => ({ start: m.index, end: m.index + m[0].length }))
  const markers = bolds.flatMap((bold) => [
    { start: bold.start, end: bold.start + BOLD_MARKER_LENGTH },
    { start: bold.end - BOLD_MARKER_LENGTH, end: bold.end },
  ])
  const inner = bolds.map((bold) => ({ start: bold.start + BOLD_MARKER_LENGTH, end: bold.end - BOLD_MARKER_LENGTH }))
  // 回答若跟檢查時的不一樣（理論上不會），超出範圍的位置直接略過，不要切錯字
  const ranges = unsupported.filter((r) => 0 <= r.start && r.start < r.end && r.end <= answer.length)
  const cuts = [
    ...new Set([0, answer.length, ...[...markers, ...ranges].flatMap((r) => [r.start, r.end])]),
  ].sort((a, b) => a - b)
  return cuts
    .slice(0, -1)
    .map((start, i) => ({ start, end: cuts[i + 1] }))
    .filter(({ start, end }) => end > start && !covers({ ranges: markers, start, end }))
    .map(({ start, end }) => ({
      text: answer.slice(start, end),
      isBold: covers({ ranges: inner, start, end }),
      isUnsupported: covers({ ranges, start, end }),
      endsUnsupported: ranges.some((range) => range.end === end),
    }))
}

/** 回答下方的檢查狀態說明 */
export const describeFaithfulness = (faithfulness: Faithfulness): string => {
  if (faithfulness.state === 'checking') return '逐句檢查依據中…'
  if (faithfulness.state === 'failed') return `未檢查依據：${faithfulness.message}`
  const count = faithfulness.unsupported.length
  if (count === 0) return `已逐句檢查：${faithfulness.sentences} 句都在引用片段中找得到依據`
  return `已逐句檢查：${faithfulness.sentences} 句中有 ${count} 句在引用片段中找不到依據（淡色標示），請自行查證原文`
}
