import type { AnswerEvent, Faithfulness, UnsupportedSentence } from '../types'

export type RawEvent = { event: string; data: string }

/**
 * 從累積的文字中切出完整的 SSE 事件；最後一段可能還沒收完，原樣放回 rest 等下一批資料。
 * 網路分包不會剛好切在事件邊界上，所以不能把每次 read() 的內容當成完整事件。
 */
export const parseSseBuffer = (buffer: string): { events: RawEvent[]; rest: string } => {
  const blocks = buffer.replace(/\r\n/g, '\n').split('\n\n')
  const rest = blocks.pop() ?? ''
  const events = blocks.filter((block) => block.trim()).map(parseBlock)
  return { events, rest }
}

const parseBlock = (block: string): RawEvent => {
  const lines = block.split('\n')
  const field = (name: string) =>
    lines.filter((line) => line.startsWith(`${name}:`)).map((line) => line.slice(name.length + 1).trimStart())
  return {
    event: field('event')[0] ?? 'message',
    data: field('data').join('\n'),
  }
}

export const toAnswerEvent = ({ event, data }: RawEvent): AnswerEvent | null => {
  const payload = JSON.parse(data)
  if (event === 'delta') return { type: 'delta', text: payload.text }
  if (event === 'rewritten') return { type: 'rewritten', question: payload.question }
  if (event === 'tool') {
    const { name, arguments: args, summary, is_error: isError, proposal } = payload
    return {
      type: 'tool',
      step: {
        name,
        arguments: args,
        summary,
        isError,
        proposal: proposal ?? null,
      },
    }
  }
  if (event === 'citations') return { type: 'citations', citations: payload }
  if (event === 'faithfulness') return { type: 'faithfulness', faithfulness: toFaithfulness(payload) }
  if (event === 'error') return { type: 'error', message: payload.message }
  return null
}

const toFaithfulness = (payload: {
  status: string
  sentences?: number
  unsupported?: UnsupportedSentence[]
  message?: string
}): Faithfulness => {
  if (payload.status === 'checked')
    return { state: 'checked', sentences: payload.sentences ?? 0, unsupported: payload.unsupported ?? [] }
  if (payload.status === 'failed') return { state: 'failed', message: payload.message ?? '' }
  return { state: 'checking' }
}
