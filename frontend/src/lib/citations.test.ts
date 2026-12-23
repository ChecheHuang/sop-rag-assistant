import { describe, expect, it } from 'vitest'
import { parseAnswer, splitByCitations } from './citations'

describe('splitByCitations', () => {
  it('把引用編號切成獨立的部分', () => {
    expect(splitByCitations('每 500 小時更換 [2]。隔離 [1][3]')).toEqual([
      { type: 'text', text: '每 500 小時更換 ' },
      { type: 'cite', number: 2 },
      { type: 'text', text: '。隔離 ' },
      { type: 'cite', number: 1 },
      { type: 'cite', number: 3 },
    ])
  })

  it('[1, 3] 這種寫法拆成兩個引用', () => {
    expect(splitByCitations('見[1，3]')).toEqual([
      { type: 'text', text: '見' },
      { type: 'cite', number: 1 },
      { type: 'cite', number: 3 },
    ])
  })

  it('沒有引用時整段是文字', () => {
    expect(splitByCitations('文件中沒有相關資訊。')).toEqual([{ type: 'text', text: '文件中沒有相關資訊。' }])
  })
})

describe('parseAnswer', () => {
  it('把 **粗體** 切成獨立的段落，不留星號', () => {
    expect(parseAnswer('- **機台編號**：CNC-A02')).toEqual([
      { isBold: false, parts: [{ type: 'text', text: '- ' }] },
      { isBold: true, parts: [{ type: 'text', text: '機台編號' }] },
      { isBold: false, parts: [{ type: 'text', text: '：CNC-A02' }] },
    ])
  })

  it('粗體裡的引用編號仍然是引用', () => {
    expect(parseAnswer('**立即停機 [3]**')).toEqual([
      { isBold: true, parts: [{ type: 'text', text: '立即停機 ' }, { type: 'cite', number: 3 }] },
    ])
  })

  it('沒有成對的星號照原樣顯示', () => {
    expect(parseAnswer('2 ** 3 與 **還沒收完')).toEqual([
      { isBold: false, parts: [{ type: 'text', text: '2 ** 3 與 **還沒收完' }] },
    ])
  })
})
