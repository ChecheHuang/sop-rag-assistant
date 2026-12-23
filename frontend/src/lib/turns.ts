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

export const INCOMPLETE_MESSAGE = '連線中途斷掉，回答可能不完整；這一輪不會帶進之後的追問'

/**
 * 串流結束時呼叫：只有收到 citations 才算答完（applyEvent 會把它標成 done）。
 * 還停在「回答中」代表連線中途斷掉，半截的回答不能當成歷史送給後端。
 */
export const finishStream = (turn: Turn): Turn =>
  turn.status === 'streaming' ? { ...turn, status: 'incomplete', error: INCOMPLETE_MESSAGE } : turn

/** 有草稿正在送出開單：這時清掉對話，單建立了使用者卻看不到單號 */
export const isCreatingOrder = (turns: Turn[]): boolean =>
  turns.some((turn) => turn.steps.some((step) => step.confirmation?.state === 'creating'))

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
