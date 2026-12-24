// Microsoft 登入（MSAL）的設定與錯誤訊息；實際開視窗登入在 src/entra.ts

/** 只要 ID token：本系統拿它換自己的 token，不需要呼叫 Microsoft Graph 的權限 */
export const LOGIN_SCOPES = ['openid', 'profile']
export const REDIRECT_PATH = '/redirect.html'

export const msalConfiguration = ({
  clientId,
  authority,
  origin,
}: {
  clientId: string
  authority: string
  origin: string
}) => ({
  auth: { clientId, authority, redirectUri: `${origin}${REDIRECT_PATH}` },
  // 只放記憶體：ID token 拿到就換成本系統的 token，不必留在瀏覽器；重新整理或登出就沒了
  cache: { cacheLocation: 'memoryStorage' },
})

const MSAL_ERROR_MESSAGES: Record<string, string | null> = {
  // 使用者自己關掉視窗不算錯誤，不必顯示
  user_cancelled: null,
  popup_window_error: '瀏覽器擋下了 Microsoft 登入視窗，請允許這個網站開啟彈出視窗後再試一次',
  empty_window_error: '瀏覽器擋下了 Microsoft 登入視窗，請允許這個網站開啟彈出視窗後再試一次',
  interaction_in_progress: 'Microsoft 登入視窗已經開著，請先完成或關掉它',
}

/** MSAL 的錯誤有 errorCode；後端回的錯誤是一般的 Error。回傳 null 代表不必顯示 */
export const signInErrorMessage = (error: unknown): string | null => {
  const code = (error as { errorCode?: unknown } | null)?.errorCode
  if (typeof code === 'string' && code in MSAL_ERROR_MESSAGES) return MSAL_ERROR_MESSAGES[code]
  if (typeof code === 'string') return `Microsoft 登入失敗（${code}）`
  if (error instanceof Error) return error.message
  return 'Microsoft 登入失敗'
}
