import type { ToolStep } from '../types'

const text = (value: unknown): string => (typeof value === 'string' ? value : '')

// 工具名稱 → 給使用者看的動作說明；後端新增工具而這裡還沒對應時，直接顯示工具名稱
const ACTIONS: Record<string, (args: Record<string, unknown>) => string> = {
  search_documents: (args) => `搜尋文件「${text(args.query)}」`,
  find_work_orders: (args) => {
    const conditions = [text(args.order_no), text(args.machine_id)].filter(Boolean).join('、')
    return conditions ? `查詢維修單（${conditions}）` : '查詢維修單'
  },
  create_work_order: (args) => `建立維修單（${text(args.machine_id)}）`,
}

export const describeStep = (step: ToolStep): string => ACTIONS[step.name]?.(step.arguments) ?? step.name
