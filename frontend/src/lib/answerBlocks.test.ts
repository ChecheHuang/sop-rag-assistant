import { describe, expect, it } from 'vitest'
import { answerBlocks } from './answerBlocks'
import { answerRuns } from './faithfulness'

const text = (value: string) => ({ type: 'text', text: value, unsupported: [] })
const item = (value: string) => ({ text: value, unsupported: [] })

// 模型實際的回答（照原樣，含 *   多個空白）
const CITED_AT_LIST_END = [
  '料號 PN-1001-A（鋁合金外殼，上蓋）的檢驗標準如下：',
  '',
  '*   檢驗項目：外觀',
  '*   允收標準：無刮傷、無壓痕，色差 ΔE ≤ 1.5',
  '*   抽樣方式：AQL 0.65',
  '*   檢驗頻率：每批 [1]',
].join('\n')

describe('answerBlocks：清單', () => {
  it('* 開頭的行畫成無序清單，條列符號與後面的空白不顯示', () => {
    expect(answerBlocks({ answer: CITED_AT_LIST_END, unsupported: [] })).toEqual([
      text('料號 PN-1001-A（鋁合金外殼，上蓋）的檢驗標準如下：'),
      {
        type: 'list',
        isOrdered: false,
        start: 1,
        items: [
          item('檢驗項目：外觀'),
          item('允收標準：無刮傷、無壓痕，色差 ΔE ≤ 1.5'),
          item('抽樣方式：AQL 0.65'),
          item('檢驗頻率：每批 [1]'),
        ],
      },
    ])
  })

  it('清單後面空一行的引用編號是另一段文字', () => {
    const answer = '如下：\n\n* 檢驗項目：色差\n* 檢驗頻率：每批\n\n[1]'

    expect(answerBlocks({ answer, unsupported: [] })).toEqual([
      text('如下：'),
      { type: 'list', isOrdered: false, start: 1, items: [item('檢驗項目：色差'), item('檢驗頻率：每批')] },
      text('[1]'),
    ])
  })

  it('1. 開頭的行畫成有序清單，保留起始編號', () => {
    expect(answerBlocks({ answer: '3. 關機\n4. 斷電', unsupported: [] })).toEqual([
      { type: 'list', isOrdered: true, start: 3, items: [item('關機'), item('斷電')] },
    ])
  })

  it('項目之間空一行仍是同一個清單；種類不同就分開', () => {
    const blocks = answerBlocks({ answer: '- 甲\n\n- 乙\n1. 丙', unsupported: [] })

    expect(blocks.map((b) => (b.type === 'list' ? [b.isOrdered, b.items.length] : b.type))).toEqual([
      [false, 2],
      [true, 1],
    ])
  })

  it('縮排的子項目攤平在同一個清單，不出錯', () => {
    const [list] = answerBlocks({ answer: '- 甲\n  - 甲之一\n- 乙', unsupported: [] })

    expect(list).toEqual({
      type: 'list',
      isOrdered: false,
      start: 1,
      items: [item('甲'), item('甲之一'), item('乙')],
    })
  })

  it('粗體、分隔線、數字乘號不是清單', () => {
    const answer = '**重點**：停機\n---\n2 ** 3'

    expect(answerBlocks({ answer, unsupported: [] })).toEqual([text(answer)])
  })

  it('沒有清單時整段原樣保留，段落之間的空白行也在', () => {
    expect(answerBlocks({ answer: '第一段。\n\n第二段。', unsupported: [] })).toEqual([text('第一段。\n\n第二段。')])
  })

  it('tab 或多個空白縮排的項目也認得', () => {
    const [list] = answerBlocks({ answer: '\t- 甲\n    - 乙', unsupported: [] })

    expect(list).toEqual({ type: 'list', isOrdered: false, start: 1, items: [item('甲'), item('乙')] })
  })

  it('後面還沒有字的條列符號（串流中）不畫成空項目', () => {
    expect(answerBlocks({ answer: '- 甲\n- ', unsupported: [] })).toEqual([
      { type: 'list', isOrdered: false, start: 1, items: [item('甲')] },
      text('- '),
    ])
    expect(answerBlocks({ answer: '1. ', unsupported: [] })).toEqual([text('1. ')])
  })

  it('分隔線與年份開頭的行不是清單', () => {
    for (const answer of ['* * *', '- - -', '2024. 年度報告', '１. 全形數字'])
      expect(answerBlocks({ answer, unsupported: [] })).toEqual([text(answer)])
  })

  it('程式碼圍欄裡的「- 」當文字，圍欄外照樣是清單', () => {
    const answer = '```\n- 範例\n```\n- 甲'

    expect(answerBlocks({ answer, unsupported: [] })).toEqual([
      text('```\n- 範例\n```'),
      { type: 'list', isOrdered: false, start: 1, items: [item('甲')] },
    ])
  })

  it('Windows 換行的 \\r 不留在項目裡', () => {
    expect(answerBlocks({ answer: '如下：\r\n\r\n- 甲\r\n- 乙', unsupported: [] })).toEqual([
      text('如下：'),
      { type: 'list', isOrdered: false, start: 1, items: [item('甲'), item('乙')] },
    ])
  })

  it('空回答（串流剛開始）不產生任何段落', () => {
    expect(answerBlocks({ answer: '', unsupported: [] })).toEqual([])
  })
})

describe('answerBlocks：沒依據的位置', () => {
  it('包含條列符號的句子範圍換算成項目內容裡的位置', () => {
    const start = CITED_AT_LIST_END.indexOf('*   抽樣方式')
    const end = start + '*   抽樣方式：AQL 0.65'.length

    const [, list] = answerBlocks({ answer: CITED_AT_LIST_END, unsupported: [{ start, end }] })

    expect(list.type === 'list' && list.items[2]).toEqual({
      text: '抽樣方式：AQL 0.65',
      unsupported: [{ start: 0, end: '抽樣方式：AQL 0.65'.length }],
    })
  })

  it('文字段裡的範圍扣掉前面的段落', () => {
    const answer = '- 甲\n\n乙句。丙句。'
    const start = answer.indexOf('丙句')

    const [, paragraph] = answerBlocks({ answer, unsupported: [{ start, end: start + 3 }] })

    expect(paragraph).toEqual({ type: 'text', text: '乙句。丙句。', unsupported: [{ start: 3, end: 6 }] })
  })

  it('位置是 UTF-16 單位：表情符號在前面也不會錯開', () => {
    const answer = '😀說明：\n- 甲 [1]\n- 乙 [1]'
    const start = answer.indexOf('- 乙')

    const [, list] = answerBlocks({ answer, unsupported: [{ start, end: answer.length }] })

    expect(list.type === 'list' && list.items[1]).toEqual({ text: '乙 [1]', unsupported: [{ start: 0, end: 5 }] })
  })

  it('句子邊界在粗體中間時，換算後交給 answerRuns 仍是粗體、不印出 **', () => {
    const answer = '- **甲 [1]。乙 [1]。**'
    const start = answer.indexOf('乙')

    const [list] = answerBlocks({ answer, unsupported: [{ start, end: start + '乙 [1]。'.length }] })
    const slice = list.type === 'list' ? list.items[0] : null

    expect(slice?.text).toBe('**甲 [1]。乙 [1]。**')
    expect(answerRuns({ answer: slice!.text, unsupported: slice!.unsupported })).toEqual([
      { text: '甲 [1]。', isBold: true, isUnsupported: false, endsUnsupported: false },
      { text: '乙 [1]。', isBold: true, isUnsupported: true, endsUnsupported: true },
    ])
  })

  it('超出回答範圍的位置略過', () => {
    expect(answerBlocks({ answer: '甲。', unsupported: [{ start: 1, end: 99 }] })).toEqual([text('甲。')])
  })
})
