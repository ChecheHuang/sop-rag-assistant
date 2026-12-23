import type { HistoryTurn, Turn } from '../types'

// 與後端 domain/conversation.py 相同：超過的後端會回 422
export const MAX_HISTORY_TURNS = 4
export const MAX_HISTORY_ANSWER_CHARS = 2000

/**
 * 下一題要帶給後端的前幾輪對話：只帶回答完成的，失敗或還在回答的不算，舊的在前。
 * 回答太長時截掉後段（以 code point 計），追問要看的只是它在講什麼。
 */
export const historyFor = (turns: Turn[]): HistoryTurn[] =>
  turns
    .filter((turn) => turn.status === 'done' && turn.answer.trim() !== '')
    .slice(-MAX_HISTORY_TURNS)
    .map((turn) => ({ question: turn.question, answer: truncate(turn.answer) }))

// 以 code point 計算長度，跟後端 Python 的 len() 一致；用 slice 會切斷表情符號這類 surrogate pair，
// 送出半個字元後端會回 422，之後每次追問都會失敗
const truncate = (text: string): string => Array.from(text).slice(0, MAX_HISTORY_ANSWER_CHARS).join('')
