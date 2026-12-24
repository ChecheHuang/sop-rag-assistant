import { describe, expect, it } from 'vitest'
import { LOGIN_SCOPES, msalConfiguration, signInErrorMessage } from './entra'

describe('msalConfiguration', () => {
  it('回呼頁用目前網站的網址，快取放 sessionStorage', () => {
    expect(
      msalConfiguration({
        clientId: 'client',
        authority: 'https://login.microsoftonline.com/tenant',
        origin: 'http://localhost:3000',
      }),
    ).toEqual({
      auth: {
        clientId: 'client',
        authority: 'https://login.microsoftonline.com/tenant',
        redirectUri: 'http://localhost:3000/redirect.html',
      },
      cache: { cacheLocation: 'sessionStorage' },
    })
  })

  it('只要 ID token 需要的 scope', () => {
    expect(LOGIN_SCOPES).toEqual(['openid', 'profile'])
  })
})

describe('signInErrorMessage', () => {
  it('使用者自己關掉視窗時不顯示錯誤', () => {
    expect(signInErrorMessage({ errorCode: 'user_cancelled' })).toBeNull()
  })

  it('彈出視窗被擋時提示怎麼處理', () => {
    expect(signInErrorMessage({ errorCode: 'popup_window_error' })).toContain('允許')
  })

  it('其他 MSAL 錯誤帶上代碼', () => {
    expect(signInErrorMessage({ errorCode: 'invalid_grant' })).toBe('Microsoft 登入失敗（invalid_grant）')
  })

  it('後端回的錯誤照原本的訊息', () => {
    expect(signInErrorMessage(new Error('Microsoft 登入驗證失敗'))).toBe('Microsoft 登入驗證失敗')
    expect(signInErrorMessage(null)).toBe('Microsoft 登入失敗')
  })
})
