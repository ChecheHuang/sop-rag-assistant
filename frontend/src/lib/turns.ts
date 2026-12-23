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

export const CHECK_INTERRUPTED_MESSAGE = '連線在檢查完成前就斷了'

// 檢查還在進行中就斷線：不能一直顯示「檢查中」，改成未檢查
const stopChecking = (turn: Turn): Turn =>
  turn.faithfulness?.state === 'checking'
    ? { ...turn, faithfulness: { state: 'failed', message: CHECK_INTERRUPTED_MESSAGE } }
    : turn

/**
 * 串流結束時呼叫：只有收到 citations 才算答完（applyEvent 會把它標成 done）。
 * 還停在「回答中」代表連線中途斷掉，半截的回答不能當成歷史送給後端。
 */
export const finishStream = (turn: Turn): Turn =>
  turn.status === 'streaming'
    ? { ...turn, status: 'incomplete', error: INCOMPLETE_MESSAGE }
    : stopChecking(turn)

/**
 * 串流途中出錯（fetch 失敗、讀取中斷）時呼叫。已經收到引用的回答是完整的，不降級成失敗，
 * 只把還在進行的檢查改成未檢查；還沒答完的才標成失敗。
 */
export const failStream = ({ turn, message }: { turn: Turn; message: string }): Turn =>
  turn.status === 'done' ? stopChecking(turn) : { ...turn, status: 'error', error: message }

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
