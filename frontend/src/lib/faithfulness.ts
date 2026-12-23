import type { Faithfulness } from '../types'

export type MarkedSegment = { text: string; isUnsupported: boolean }

/**
 * 把回答切成「有依據／沒依據」的段落。後端送的是沒依據的句子原文（不送位置：Python 與 JavaScript
 * 算字元的方式不同，遇到表情符號這類字就會錯開），這裡依序在回答裡找出來；找不到的句子略過。
 */
export const markUnsupported = ({ answer, unsupported }: { answer: string; unsupported: string[] }): MarkedSegment[] => {
  const { segments, end } = unsupported.reduce<{ segments: MarkedSegment[]; end: number }>(
    (acc, sentence) => {
      const start = sentence ? answer.indexOf(sentence, acc.end) : -1
      if (start === -1) return acc
      return {
        segments: [
          ...acc.segments,
          ...(start > acc.end ? [{ text: answer.slice(acc.end, start), isUnsupported: false }] : []),
          { text: sentence, isUnsupported: true },
        ],
        end: start + sentence.length,
      }
    },
    { segments: [], end: 0 },
  )
  return end < answer.length ? [...segments, { text: answer.slice(end), isUnsupported: false }] : segments
}

/** 回答下方的檢查狀態說明 */
export const describeFaithfulness = (faithfulness: Faithfulness): string => {
  if (faithfulness.state === 'checking') return '逐句檢查依據中…'
  if (faithfulness.state === 'failed') return `未檢查依據：${faithfulness.message}`
  const count = faithfulness.unsupported.length
  if (count === 0) return `已逐句檢查：${faithfulness.sentences} 句都在引用片段中找得到依據`
  return `已逐句檢查：${faithfulness.sentences} 句中有 ${count} 句在引用片段中找不到依據（淡色標示），請自行查證原文`
}
