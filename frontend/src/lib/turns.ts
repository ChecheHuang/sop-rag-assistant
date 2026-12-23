import type { AnswerEvent, Confirmation, Turn } from '../types'

/** 把一個串流事件套用到該輪問答上；帶草稿的步驟一開始就是「等確認」 */
export const applyEvent = (turn: Turn, event: AnswerEvent): Turn => {
  if (event.type === 'delta') return { ...turn, answer: turn.answer + event.text }
  if (event.type === 'rewritten') return { ...turn, rewrittenQuestion: event.question }
  if (event.type === 'tool') {
    const step = event.step.proposal ? { ...event.step, confirmation: { state: 'pending' } as const } : event.step
    return { ...turn, steps: [...turn.steps, step] }
  }
  if (event.type === 'citations') return { ...turn, citations: event.citations, status: 'done' }
  if (event.type === 'faithfulness') return { ...turn, faithfulness: event.faithfulness }
  return { ...turn, status: 'error', error: event.message }
}

export const setConfirmation = ({
  turn,
  stepIndex,
  confirmation,
}: {
  turn: Turn
  stepIndex: number
  confirmation: Confirmation
}): Turn => ({
  ...turn,
  steps: turn.steps.map((step, index) => (index === stepIndex ? { ...step, confirmation } : step)),
})
