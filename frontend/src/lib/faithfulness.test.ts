import { describe, expect, it } from 'vitest'
import { describeFaithfulness, markUnsupported } from './faithfulness'

describe('markUnsupported', () => {
  it('把沒依據的句子切出來，其餘原樣保留', () => {
    const answer = '每 500 小時更換 [1]。油壓 9 MPa [2]。\n- 每天清潔 [1]'

    const segments = markUnsupported({ answer, unsupported: ['油壓 9 MPa [2]。'] })

    expect(segments).toEqual([
      { text: '每 500 小時更換 [1]。', isUnsupported: false },
      { text: '油壓 9 MPa [2]。', isUnsupported: true },
      { text: '\n- 每天清潔 [1]', isUnsupported: false },
    ])
    expect(segments.map((s) => s.text).join('')).toBe(answer)
  })

  it('相同的句子出現兩次時依序對應', () => {
    const segments = markUnsupported({ answer: '甲。乙。甲。', unsupported: ['甲。', '甲。'] })

    expect(segments.filter((s) => s.isUnsupported)).toHaveLength(2)
    expect(segments.map((s) => s.text).join('')).toBe('甲。乙。甲。')
  })

  it('找不到的句子略過，沒有要標的就是整段', () => {
    expect(markUnsupported({ answer: '甲。', unsupported: ['丙。', ''] })).toEqual([
      { text: '甲。', isUnsupported: false },
    ])
  })
})

describe('describeFaithfulness', () => {
  it('依狀態說明', () => {
    expect(describeFaithfulness({ state: 'checking' })).toBe('逐句檢查依據中…')
    expect(describeFaithfulness({ state: 'failed', message: 'HTTP 503' })).toBe('未檢查依據：HTTP 503')
    expect(describeFaithfulness({ state: 'checked', sentences: 3, unsupported: [] })).toContain('3 句都')
    expect(
      describeFaithfulness({ state: 'checked', sentences: 3, unsupported: [{ text: '甲。', cited: [1] }] }),
    ).toContain('有 1 句在引用片段中找不到依據')
  })
})
