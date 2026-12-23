import { describe, expect, it } from 'vitest'
import { parseSseBuffer, toAnswerEvent } from './sse'

describe('parseSseBuffer', () => {
  it('切出完整事件，未完成的部分留到下一次', () => {
    const { events, rest } = parseSseBuffer('event: delta\ndata: {"text": "每 500"}\n\nevent: delta\ndata: {"te')

    expect(events).toEqual([{ event: 'delta', data: '{"text": "每 500"}' }])
    expect(rest).toBe('event: delta\ndata: {"te')
  })

  it('略過只有註解的保持連線區塊', () => {
    const { events, rest } = parseSseBuffer(': ping - 2026-12-24 02:00:00\n\nevent: delta\ndata: {"text": "嗨"}\n\n: ping\n\n')

    expect(events).toEqual([{ event: 'delta', data: '{"text": "嗨"}' }])
    expect(rest).toBe('')
  })

  it('接受 CRLF 換行', () => {
    const { events, rest } = parseSseBuffer('event: citations\r\ndata: []\r\n\r\n')

    expect(events).toEqual([{ event: 'citations', data: '[]' }])
    expect(rest).toBe('')
  })
})

describe('toAnswerEvent', () => {
  it('依事件名稱轉成對應的型別', () => {
    expect(toAnswerEvent({ event: 'delta', data: '{"text": "嗨"}' })).toEqual({
      type: 'delta',
      text: '嗨',
    })
    expect(toAnswerEvent({ event: 'error', data: '{"message": "壞了"}' })).toEqual({
      type: 'error',
      message: '壞了',
    })
    expect(toAnswerEvent({ event: 'rewritten', data: '{"question": "PN-2002-B 的檢驗標準？"}' })).toEqual({
      type: 'rewritten',
      question: 'PN-2002-B 的檢驗標準？',
    })
    expect(toAnswerEvent({ event: 'faithfulness', data: '{"status": "checking"}' })).toEqual({
      type: 'faithfulness',
      faithfulness: { state: 'checking' },
    })
    expect(
      toAnswerEvent({
        event: 'faithfulness',
        data: '{"status": "checked", "sentences": 2, "unsupported": [{"text": "甲。", "cited": [1], "start": 3, "end": 5}]}',
      }),
    ).toEqual({
      type: 'faithfulness',
      faithfulness: { state: 'checked', sentences: 2, unsupported: [{ text: '甲。', cited: [1], start: 3, end: 5 }] },
    })
    expect(toAnswerEvent({ event: 'faithfulness', data: '{"status": "failed", "message": "HTTP 503"}' })).toEqual({
      type: 'faithfulness',
      faithfulness: { state: 'failed', message: 'HTTP 503' },
    })
    expect(toAnswerEvent({ event: 'ping', data: '{}' })).toBeNull()
  })

  it('工具步驟的欄位轉成前端的命名', () => {
    const data =
      '{"name": "find_work_orders", "arguments": {"machine_id": "CNC-A01"}, "summary": "找到 1 張維修單", "is_error": false}'

    expect(toAnswerEvent({ event: 'tool', data })).toEqual({
      type: 'tool',
      step: {
        name: 'find_work_orders',
        arguments: { machine_id: 'CNC-A01' },
        summary: '找到 1 張維修單',
        isError: false,
        proposal: null,
      },
    })
  })

  it('開單工具帶著等確認的草稿', () => {
    const proposal = {
      machine_id: 'CNC-A02',
      description: '主軸有異音',
      priority: 'normal',
    }
    const data = JSON.stringify({
      name: 'create_work_order',
      arguments: {},
      summary: '',
      is_error: false,
      proposal,
    })

    expect(toAnswerEvent({ event: 'tool', data })).toMatchObject({
      step: { proposal },
    })
  })
})
