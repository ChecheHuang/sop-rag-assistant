import { describe, expect, it } from 'vitest'
import type { ToolStep, Turn } from '../types'
import {
  applyEvent,
  CHECK_INTERRUPTED_MESSAGE,
  failStream,
  finishStream,
  INCOMPLETE_MESSAGE,
  isCreatingOrder,
  setConfirmation,
} from './turns'

const turn: Turn = {
  id: 1,
  question: '問題',
  answer: '',
  steps: [],
  citations: [],
  status: 'streaming',
}
const step = (proposal: ToolStep['proposal']): ToolStep => ({
  name: 'create_work_order',
  arguments: {},
  summary: '',
  isError: false,
  proposal,
})
const draft = {
  machine_id: 'CNC-A02',
  description: '主軸有異音',
  priority: 'normal',
}

describe('applyEvent', () => {
  it('文字接在回答後面，引用到了就結束', () => {
    const answered = applyEvent(applyEvent(turn, { type: 'delta', text: '每 500 ' }), { type: 'delta', text: '小時' })
    const done = applyEvent(answered, { type: 'citations', citations: [] })

    expect([done.answer, done.status]).toEqual(['每 500 小時', 'done'])
    expect(turn.answer).toBe('')
  })

  it('帶草稿的步驟從「等確認」開始，其他步驟沒有確認狀態', () => {
    const withDraft = applyEvent(turn, { type: 'tool', step: step(draft) })
    const withoutDraft = applyEvent(turn, { type: 'tool', step: step(null) })

    expect(withDraft.steps[0].confirmation).toEqual({ state: 'pending' })
    expect(withoutDraft.steps[0].confirmation).toBeUndefined()
  })

  it('記下改寫後拿去檢索的問題', () => {
    expect(applyEvent(turn, { type: 'rewritten', question: 'PN-2002-B 的檢驗標準？' }).rewrittenQuestion).toBe(
      'PN-2002-B 的檢驗標準？',
    )
  })

  it('檢查結果在回答結束後才到，不改變回答的狀態', () => {
    const done = applyEvent(turn, { type: 'citations', citations: [] })
    const checked = applyEvent(done, { type: 'faithfulness', faithfulness: { state: 'failed', message: '逾時' } })

    expect([checked.status, checked.faithfulness]).toEqual(['done', { state: 'failed', message: '逾時' }])
  })

  it('錯誤事件把這一輪標成失敗', () => {
    expect(applyEvent(turn, { type: 'error', message: '金鑰無效' })).toMatchObject({
      status: 'error',
      error: '金鑰無效',
    })
  })
})

describe('finishStream', () => {
  it('沒收到 citations 就結束的回答標成不完整', () => {
    const cut = finishStream(applyEvent(turn, { type: 'delta', text: '每 500 ' }))

    expect([cut.status, cut.error]).toEqual(['incomplete', INCOMPLETE_MESSAGE])
  })

  it('已經答完或失敗的不動', () => {
    const done = applyEvent(turn, { type: 'citations', citations: [] })
    const failed = applyEvent(turn, { type: 'error', message: '金鑰無效' })

    expect(finishStream(done)).toBe(done)
    expect(finishStream(failed)).toBe(failed)
  })
})

describe('串流中斷時不把已答完的回答降級', () => {
  const answered = applyEvent(applyEvent(turn, { type: 'citations', citations: [] }), {
    type: 'faithfulness',
    faithfulness: { state: 'checking' },
  })
  const interrupted = { state: 'failed', message: CHECK_INTERRUPTED_MESSAGE }

  it('正常結束時還在檢查中，改成未檢查', () => {
    expect(finishStream(answered)).toMatchObject({ status: 'done', faithfulness: interrupted })
  })

  it('讀取出錯時，已答完的維持 done，只停掉檢查', () => {
    expect(failStream({ turn: answered, message: 'network error' })).toMatchObject({
      status: 'done',
      faithfulness: interrupted,
    })
  })

  it('還沒答完就出錯的標成失敗', () => {
    expect(failStream({ turn, message: 'network error' })).toMatchObject({ status: 'error', error: 'network error' })
  })
})

describe('isCreatingOrder', () => {
  it('有草稿正在送出開單時為真', () => {
    const creating = setConfirmation({ turn: { ...turn, steps: [step(draft)] }, stepIndex: 0, confirmation: { state: 'creating' } })
    const pending = applyEvent(turn, { type: 'tool', step: step(draft) })

    expect(isCreatingOrder([pending, creating])).toBe(true)
    expect(isCreatingOrder([pending])).toBe(false)
  })
})

describe('setConfirmation', () => {
  it('只改指定的那一步', () => {
    const two = { ...turn, steps: [step(draft), step(draft)] }

    const updated = setConfirmation({
      turn: two,
      stepIndex: 1,
      confirmation: { state: 'created', orderNo: 'WO-00004' },
    })

    expect(updated.steps.map((s) => s.confirmation?.state)).toEqual([undefined, 'created'])
    expect(two.steps[1].confirmation).toBeUndefined()
  })
})
