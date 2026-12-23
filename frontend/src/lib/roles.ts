import type { User } from '../types'

// 對應後端 domain/auth.py 的角色與權限代號
export const ROLE_LABELS: Record<string, string> = {
  staff: '一般同仁',
  engineer: '設備工程師',
  admin: '文件管理員',
}

export const CREATE_WORK_ORDERS = 'create_work_orders'
export const MANAGE_DOCUMENTS = 'manage_documents'
export const VIEW_USAGE = 'view_usage'

export const can = (user: User, permission: string): boolean => user.permissions.includes(permission)

/** 上傳時可以選的可見範圍；roles 是送給後端的 allowed_roles，後端會自動加上文件管理員 */
export const AUDIENCES: { label: string; roles: string[] }[] = [
  // 後端對「沒指定」的處理：新文件所有登入者可看，改版沿用舊版的對象（不會把限閱文件變公開）
  { label: '不限定（改版沿用原對象）', roles: [] },
  { label: '設備工程師與文件管理員', roles: ['engineer'] },
  { label: '只有文件管理員', roles: ['admin'] },
]

/** 文件清單上的標示；所有人都能看的文件不標 */
export const audienceLabel = (allowedRoles: string[] | null): string | null =>
  allowedRoles ? `限 ${allowedRoles.map((role) => ROLE_LABELS[role] ?? role).join('、')}` : null
