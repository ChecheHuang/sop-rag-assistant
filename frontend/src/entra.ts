import type { IPublicClientApplication } from '@azure/msal-browser'
import { LOGIN_SCOPES, msalConfiguration } from './lib/entra'

type EntraClient = { clientId: string; authority: string }

// 同一組設定只建一次 MSAL：它初始化時會讀寫快取，重複建會互相覆蓋
const clients = new Map<string, Promise<IPublicClientApplication>>()

const createClient = async ({ clientId, authority }: EntraClient): Promise<IPublicClientApplication> => {
  // 動態載入：沒啟用 Microsoft 登入的環境不必下載 MSAL
  const { createStandardPublicClientApplication } = await import('@azure/msal-browser')
  return createStandardPublicClientApplication(msalConfiguration({ clientId, authority, origin: window.location.origin }))
}

const clientFor = ({ clientId, authority }: EntraClient): Promise<IPublicClientApplication> => {
  const cacheKey = `${authority}|${clientId}`
  const existing = clients.get(cacheKey)
  if (existing) return existing
  const created = createClient({ clientId, authority })
  clients.set(cacheKey, created)
  return created
}

/**
 * 開 Microsoft 登入視窗，回傳 ID token。
 * nonce 由後端發（一次性），MSAL 帶給 Entra 並檢查回來的 ID token；後端收到時再比對一次並作廢。
 * state、PKCE 由 MSAL 產生並檢查。
 */
export const signInWithMicrosoft = async ({ nonce, ...entra }: EntraClient & { nonce: string }): Promise<string> => {
  const client = await clientFor(entra)
  const { idToken } = await client.loginPopup({ scopes: LOGIN_SCOPES, prompt: 'select_account', nonce })
  return idToken
}

/** 登出時清掉 MSAL 手上的帳號與 token；不會登出 Microsoft 本身 */
export const clearMicrosoftSession = async (): Promise<void> => {
  const created = await Promise.all(clients.values())
  await Promise.all(created.map((client) => client.clearCache()))
}
