import { useEffect, useState } from 'react'
import { authConfig } from '../api'
import { signInErrorMessage } from '../lib/entra'
import type { EntraSettings } from '../types'

// 公開的示範帳號（db/init.sql 建立），讓人不必打字就能比較三種角色看到的差別
const DEMO_ACCOUNTS = [
  {
    username: 'staff',
    password: 'demo-staff',
    label: '一般同仁',
    can: '查文件、查維修單',
  },
  {
    username: 'engineer',
    password: 'demo-engineer',
    label: '設備工程師',
    can: '加上開維修單、看限閱文件',
  },
  {
    username: 'admin',
    password: 'demo-admin',
    label: '文件管理員',
    can: '再加上傳與刪除文件',
  },
]

type Credentials = { username: string; password: string }

type MicrosoftClient = { clientId: string; authority: string }

type Props = {
  onLogin: (credentials: Credentials) => Promise<void>
  onMicrosoftLogin: (client: MicrosoftClient) => Promise<void>
}

export function LoginPanel({ onLogin, onMicrosoftLogin }: Props) {
  const [credentials, setCredentials] = useState<Credentials>({
    username: '',
    password: '',
  })
  const [error, setError] = useState<string | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [entra, setEntra] = useState<EntraSettings | null>(null)
  const [configError, setConfigError] = useState<string | null>(null)

  useEffect(() => {
    let isCancelled = false
    ;(async () => {
      try {
        const config = await authConfig()
        if (!isCancelled) setEntra(config.entra)
      } catch (error) {
        // 不默默藏起按鈕：讀不到設定時講出來，帳密與示範帳號照樣能用
        if (!isCancelled) setConfigError(`無法讀取登入設定：${(error as Error).message}`)
      }
    })()
    return () => {
      isCancelled = true
    }
  }, [])

  // 連點、或一種登入還沒回來又按另一種時，只送一次
  const attempt = async (signIn: () => Promise<void>, toMessage: (error: unknown) => string | null) => {
    if (isSubmitting) return
    setIsSubmitting(true)
    setError(null)
    try {
      await signIn()
    } catch (loginError) {
      setError(toMessage(loginError))
      setIsSubmitting(false)
    }
  }

  const submit = (submitted: Credentials) =>
    attempt(
      () => onLogin(submitted),
      (loginError) => (loginError as Error).message,
    )

  return (
    <main className="login">
      <form
        onSubmit={(e) => {
          e.preventDefault()
          submit(credentials)
        }}
      >
        <h1>SOP 文件問答助理</h1>
        <label>
          帳號
          <input
            value={credentials.username}
            autoComplete="username"
            required
            onChange={(e) => setCredentials({ ...credentials, username: e.target.value })}
          />
        </label>
        <label>
          密碼
          <input
            type="password"
            value={credentials.password}
            autoComplete="current-password"
            required
            onChange={(e) => setCredentials({ ...credentials, password: e.target.value })}
          />
        </label>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" disabled={isSubmitting}>
          {isSubmitting ? '登入中…' : '登入'}
        </button>

        {configError && <p className="error">{configError}</p>}
        {entra?.enabled && (
          <button
            type="button"
            className="microsoft-login"
            disabled={isSubmitting}
            onClick={() =>
              attempt(
                () => onMicrosoftLogin({ clientId: entra.client_id, authority: entra.authority }),
                signInErrorMessage,
              )
            }
          >
            使用 Microsoft 帳號登入
          </button>
        )}

        <p className="demo-hint">或直接用示範帳號登入，比較不同角色看到的內容：</p>
        <div className="demo-accounts">
          {DEMO_ACCOUNTS.map(({ label, can, ...account }) => (
            <button key={account.username} type="button" disabled={isSubmitting} onClick={() => submit(account)}>
              <strong>{label}</strong>
              <span>{can}</span>
            </button>
          ))}
        </div>
      </form>
    </main>
  )
}
