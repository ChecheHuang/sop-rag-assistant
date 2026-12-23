import { useState } from 'react'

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

type Props = { onLogin: (credentials: Credentials) => Promise<void> }

export function LoginPanel({ onLogin }: Props) {
  const [credentials, setCredentials] = useState<Credentials>({
    username: '',
    password: '',
  })
  const [error, setError] = useState<string | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)

  const submit = async (submitted: Credentials) => {
    // 連點或按了示範帳號又按登入時，只送一次
    if (isSubmitting) return
    setIsSubmitting(true)
    setError(null)
    try {
      await onLogin(submitted)
    } catch (loginError) {
      setError((loginError as Error).message)
      setIsSubmitting(false)
    }
  }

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
