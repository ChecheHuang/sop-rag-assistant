import type { ToolStep } from '../types'

const text = (value: unknown): string => (typeof value === 'string' ? value : '')

// 報表的查詢範圍：日期區間，有指定機台時一起顯示
const reportScope = (args: Record<string, unknown>): string =>
  [`${text(args.start_date)}～${text(args.end_date)}`, text(args.machine)].filter(Boolean).join('、')

// 工具名稱 → 給使用者看的動作說明；後端新增工具而這裡還沒對應時，直接顯示工具名稱
const ACTIONS: Record<string, (args: Record<string, unknown>) => string> = {
  search_documents: (args) => `搜尋文件「${text(args.query)}」`,
  find_work_orders: (args) => {
    const conditions = [text(args.order_no), text(args.machine_id)].filter(Boolean).join('、')
    return conditions ? `查詢維修單（${conditions}）` : '查詢維修單'
  },
  // 助理只準備草稿，使用者按確認才會成立
  create_work_order: (args) => `準備維修單草稿（${text(args.machine_id)}）`,
  get_yield_report: (args) => `查詢 AOI 良率（${reportScope(args)}）`,
  get_defect_distribution: (args) => `查詢 AOI 缺陷分布（${reportScope(args)}）`,
}

export const describeStep = (step: ToolStep): string => ACTIONS[step.name]?.(step.arguments) ?? step.name
