import { describe, expect, it } from 'vitest'
import type { Turn } from '../types'
import { historyFor, MAX_HISTORY_ANSWER_CHARS, MAX_HISTORY_TURNS } from './conversation'

const turn = (id: number, overrides: Partial<Turn> = {}): Turn => ({
  id,
  question: `問題${id}`,
  answer: `回答${id}`,
  steps: [],
  citations: [],
  status: 'done',
  ...overrides,
})

describe('historyFor', () => {
  it('只帶最近幾輪，舊的在前', () => {
    const turns = Array.from({ length: MAX_HISTORY_TURNS + 2 }, (_, i) => turn(i))

    const history = historyFor(turns)

    expect(history).toHaveLength(MAX_HISTORY_TURNS)
    expect(history.at(-1)).toEqual({ question: `問題${MAX_HISTORY_TURNS + 1}`, answer: `回答${MAX_HISTORY_TURNS + 1}` })
  })

  it('失敗、回答中、沒有內容的不帶', () => {
    const turns = [
      turn(1),
      turn(2, { status: 'error', error: '連不上' }),
      turn(3, { status: 'streaming' }),
      turn(5, { status: 'incomplete', answer: '半截' }),
      turn(4, { answer: '  ' }),
    ]

    expect(historyFor(turns)).toEqual([{ question: '問題1', answer: '回答1' }])
  })

  it('太長的回答截到後端的上限', () => {
    const history = historyFor([turn(1, { answer: '字'.repeat(MAX_HISTORY_ANSWER_CHARS + 10) })])

    expect(history[0].answer).toHaveLength(MAX_HISTORY_ANSWER_CHARS)
  })

  it('截斷時不切開表情符號這類兩個 UTF-16 單位的字', () => {
    const answer = '字'.repeat(MAX_HISTORY_ANSWER_CHARS - 1) + '😀😀'

    const [{ answer: kept }] = historyFor([turn(1, { answer })])

    expect(Array.from(kept)).toHaveLength(MAX_HISTORY_ANSWER_CHARS)
    expect(kept.endsWith('😀')).toBe(true)
  })

  it('新對話沒有歷史', () => {
    expect(historyFor([])).toEqual([])
  })
})
