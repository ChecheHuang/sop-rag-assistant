import type { HistoryTurn, Turn } from '../types'

// 與後端 domain/conversation.py 相同：超過的後端會回 422
export const MAX_HISTORY_TURNS = 4
export const MAX_HISTORY_ANSWER_CHARS = 2000

/**
 * 下一題要帶給後端的前幾輪對話：只帶回答完成的，失敗或還在回答的不算，舊的在前。
 * 回答太長時截掉後段，追問要看的只是它在講什麼。
 */
export const historyFor = (turns: Turn[]): HistoryTurn[] =>
  turns
    .filter((turn) => turn.status === 'done' && turn.answer.trim() !== '')
    .slice(-MAX_HISTORY_TURNS)
    .map((turn) => ({ question: turn.question, answer: turn.answer.slice(0, MAX_HISTORY_ANSWER_CHARS) }))
