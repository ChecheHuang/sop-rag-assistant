import { describe, expect, it } from 'vitest'
import type { User } from '../types'
import { audienceLabel, can, CREATE_WORK_ORDERS, MANAGE_DOCUMENTS } from './roles'

const engineer: User = {
  username: 'engineer',
  display_name: '李志豪',
  role: 'engineer',
  role_label: '設備工程師',
  permissions: [CREATE_WORK_ORDERS],
}

describe('can', () => {
  it('只看後端給的權限清單', () => {
    expect(can(engineer, CREATE_WORK_ORDERS)).toBe(true)
    expect(can(engineer, MANAGE_DOCUMENTS)).toBe(false)
  })
})

describe('audienceLabel', () => {
  it('沒有限定的文件不標示', () => {
    expect(audienceLabel(null)).toBeNull()
  })

  it('限定的文件列出角色名稱，不認得的角色顯示代號', () => {
    expect(audienceLabel(['engineer', 'admin'])).toBe('限 設備工程師、文件管理員')
    expect(audienceLabel(['auditor'])).toBe('限 auditor')
  })
})
