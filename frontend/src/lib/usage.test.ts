import { describe, expect, it } from 'vitest'
import { formatFaithfulness, formatRate, formatSeconds, formatTokens, formatTools } from './usage'

describe('使用紀錄的數字', () => {
  it('耗時換成秒，沒有資料時不顯示 0', () => {
    expect(formatSeconds(1234)).toBe('1.2 秒')
    expect(formatSeconds(null)).toBe('—')
  })

  it('比率在沒有任何紀錄時不會除以 0', () => {
    expect(formatRate({ part: 1, total: 8 })).toBe('12.5%')
    expect(formatRate({ part: 0, total: 0 })).toBe('—')
  })

  it('token 分輸入與輸出，沒拿到的那一邊單獨標示', () => {
    expect(formatTokens({ input: 1234.4, output: 56 })).toBe('1,234／56')
    expect(formatTokens({ input: 0, output: null })).toBe('0／—')
  })

  it('忠實度檢查：沒檢查、失敗、幾句無依據', () => {
    const checked = { status: 'checked' as const, sentences: 5, unsupported: 1, ms: 900, input_tokens: 400, output_tokens: 9, error: null }

    expect(formatFaithfulness(null)).toBe('—')
    expect(formatFaithfulness({ ...checked, status: 'failed', sentences: null, unsupported: null, error: 'HTTP 503' })).toBe('未檢查（失敗）')
    expect(formatFaithfulness(checked)).toBe('1／5 句無依據')
  })

  it('工具依呼叫順序列出並標出失敗的', () => {
    expect(
      formatTools([
        { name: 'get_yield_report', is_error: true },
        { name: 'search_documents', is_error: false },
      ]),
    ).toBe('get_yield_report（失敗） → search_documents')
    expect(formatTools([])).toBe('—')
  })
})
