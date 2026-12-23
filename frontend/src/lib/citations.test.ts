import { describe, expect, it } from 'vitest'
import { splitByCitations } from './citations'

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
