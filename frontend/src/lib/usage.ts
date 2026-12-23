import type { AskLog } from '../types'

// 沒有資料跟 0 是兩回事：供應商沒給 token、或還沒有任何紀錄時顯示這個
export const NO_DATA = '—'

export const STATUS_LABELS: Record<AskLog['status'], string> = {
  answered: '已回答',
  not_found: '找不到答案',
  error: '失敗',
}

export const formatSeconds = (ms: number | null): string => (ms === null ? NO_DATA : `${(ms / 1000).toFixed(1)} 秒`)

export const formatRate = ({ part, total }: { part: number; total: number }): string =>
  total === 0 ? NO_DATA : `${((part / total) * 100).toFixed(1)}%`

export const formatTokens = ({ input, output }: { input: number | null; output: number | null }): string => {
  const text = (count: number | null) => (count === null ? NO_DATA : Math.round(count).toLocaleString('en-US'))
  return `${text(input)}／${text(output)}`
}

export const formatFaithfulness = (faithfulness: AskLog['faithfulness']): string => {
  if (!faithfulness) return NO_DATA
  if (faithfulness.status === 'failed') return '未檢查（失敗）'
  return `${faithfulness.unsupported}／${faithfulness.sentences} 句無依據`
}

export const formatTools = (tools: AskLog['tools']): string =>
  tools.map((tool) => (tool.is_error ? `${tool.name}（失敗）` : tool.name)).join(' → ') || NO_DATA
