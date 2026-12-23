import { describe, expect, it } from 'vitest'
import { answerRuns, describeFaithfulness } from './faithfulness'

const plain = (text: string, isBold = false) => ({ text, isBold, isUnsupported: false, endsUnsupported: false })

describe('answerRuns：粗體', () => {
  it('把 **粗體** 切成獨立的段落，不留星號', () => {
    expect(answerRuns({ answer: '- **機台編號**：CNC-A02', unsupported: [] })).toEqual([
      plain('- '),
      plain('機台編號', true),
      plain('：CNC-A02'),
    ])
  })

  it('粗體裡的引用編號留在文字裡，交給 splitByCitations', () => {
    expect(answerRuns({ answer: '**立即停機 [3]**', unsupported: [] })).toEqual([plain('立即停機 [3]', true)])
  })

  it('沒有成對的星號照原樣顯示', () => {
    expect(answerRuns({ answer: '2 ** 3 與 **還沒收完', unsupported: [] })).toEqual([plain('2 ** 3 與 **還沒收完')])
  })
})

describe('answerRuns：沒依據的句子', () => {
  it('依位置標示，其餘原樣保留', () => {
    const answer = '每 500 小時更換 [1]。油壓 9 MPa [2]。\n- 每天清潔 [1]'
    const start = answer.indexOf('油壓')

    const runs = answerRuns({ answer, unsupported: [{ start, end: start + '油壓 9 MPa [2]。'.length }] })

    expect(runs.filter((r) => r.isUnsupported).map((r) => r.text)).toEqual(['油壓 9 MPa [2]。'])
    expect(runs.map((r) => r.text).join('')).toBe(answer)
  })

  it('句子邊界在粗體中間時，兩邊都還是粗體，不會印出 **', () => {
    const answer = '**第一句 [1]。第二句 [2]。**結尾'
    const start = answer.indexOf('第二句')

    const runs = answerRuns({ answer, unsupported: [{ start, end: start + '第二句 [2]。'.length }] })

    expect(runs).toEqual([
      plain('第一句 [1]。', true),
      { text: '第二句 [2]。', isBold: true, isUnsupported: true, endsUnsupported: true },
      plain('結尾'),
    ])
    expect(runs.map((r) => r.text).join('')).not.toContain('**')
  })

  it('同一句出現兩次、只有第二次沒依據時，標的是第二次', () => {
    const answer = '甲 [1]。乙 [1]。甲 [1]。'

    const runs = answerRuns({ answer, unsupported: [{ start: 12, end: 18 }] })

    expect(runs).toEqual([
      plain('甲 [1]。乙 [1]。'),
      { text: '甲 [1]。', isBold: false, isUnsupported: true, endsUnsupported: true },
    ])
  })

  it('位置用 UTF-16 單位，表情符號不會讓標示錯開', () => {
    const answer = '😀甲 [1]。乙 [1]。'

    const runs = answerRuns({ answer, unsupported: [{ start: 8, end: 14 }] })

    expect(runs.filter((r) => r.isUnsupported).map((r) => r.text)).toEqual(['乙 [1]。'])
  })

  it('超出回答範圍的位置略過', () => {
    expect(answerRuns({ answer: '甲。', unsupported: [{ start: 1, end: 99 }] })).toEqual([plain('甲。')])
  })
})

describe('describeFaithfulness', () => {
  it('依狀態說明', () => {
    expect(describeFaithfulness({ state: 'checking' })).toBe('逐句檢查依據中…')
    expect(describeFaithfulness({ state: 'failed', message: 'HTTP 503' })).toBe('未檢查依據：HTTP 503')
    expect(describeFaithfulness({ state: 'checked', sentences: 3, unsupported: [] })).toContain('3 句都')
    expect(
      describeFaithfulness({
        state: 'checked',
        sentences: 3,
        unsupported: [{ text: '甲。', cited: [1], start: 0, end: 2 }],
      }),
    ).toContain('有 1 句在引用片段中找不到依據')
  })
})
