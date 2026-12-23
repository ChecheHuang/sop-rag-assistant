import { describe, expect, it } from 'vitest'
import type { ToolStep } from '../types'
import { describeStep } from './steps'

const step = (name: string, args: Record<string, unknown>): ToolStep => ({
  name,
  arguments: args,
  summary: '',
  isError: false,
  proposal: null,
})

describe('describeStep', () => {
  it('依工具顯示動作與重點引數', () => {
    expect(describeStep(step('search_documents', { query: '主軸異音' }))).toBe('搜尋文件「主軸異音」')
    expect(describeStep(step('find_work_orders', { machine_id: 'CNC-A01', status: 'open' }))).toBe(
      '查詢維修單（CNC-A01）',
    )
    expect(describeStep(step('find_work_orders', {}))).toBe('查詢維修單')
    expect(describeStep(step('create_work_order', { machine_id: 'CNC-A02' }))).toBe('準備維修單草稿（CNC-A02）')
  })

  it('不認得的工具顯示原名稱，引數型別不對也不會壞', () => {
    expect(describeStep(step('new_tool', {}))).toBe('new_tool')
    expect(describeStep(step('search_documents', { query: 42 }))).toBe('搜尋文件「」')
  })
})
