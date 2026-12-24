import type { IPublicClientApplication } from '@azure/msal-browser'
import { LOGIN_SCOPES, msalConfiguration } from './lib/entra'

type EntraClient = { clientId: string; authority: string }

// 同一組設定只建一次 MSAL：它初始化時會讀寫快取，重複建會互相覆蓋
const clients = new Map<string, Promise<IPublicClientApplication>>()

const clientFor = ({ clientId, authority }: EntraClient): Promise<IPublicClientApplication> => {
  const cacheKey = `${authority}|${clientId}`
  const existing = clients.get(cacheKey)
  if (existing) return existing
  // 動態載入：沒啟用 Microsoft 登入的環境不必下載 MSAL
  const created = import('@azure/msal-browser').then(({ createStandardPublicClientApplication }) =>
    createStandardPublicClientApplication(
      msalConfiguration({ clientId, authority, origin: window.location.origin }),
    ),
  )
  clients.set(cacheKey, created)
  return created
}

/** 開 Microsoft 登入視窗，回傳 ID token。state、nonce、PKCE 都由 MSAL 產生並檢查 */
export const signInWithMicrosoft = async (entra: EntraClient): Promise<string> => {
  const client = await clientFor(entra)
  const { idToken } = await client.loginPopup({ scopes: LOGIN_SCOPES, prompt: 'select_account' })
  return idToken
}
