import { useEffect, useState } from 'react'
import { listAskLogs, usageSummary } from '../api'
import {
  formatFaithfulness,
  formatRate,
  formatSeconds,
  formatTokens,
  formatTools,
  STATUS_LABELS,
} from '../lib/usage'
import type { AskLogPage, UsageSummary } from '../types'

const SUMMARY_DAYS = 7
const PAGE_SIZE = 20

export function UsagePanel() {
  const [summary, setSummary] = useState<UsageSummary | null>(null)
  const [logs, setLogs] = useState<AskLogPage | null>(null)
  const [page, setPage] = useState(1)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    // 換頁很快時，較早送出的請求可能較晚回來，不能蓋掉新的那一頁
    let isCancelled = false
    ;(async () => {
      try {
        const [nextSummary, nextLogs] = await Promise.all([
          usageSummary(SUMMARY_DAYS),
          listAskLogs({ page, pageSize: PAGE_SIZE }),
        ])
        if (isCancelled) return
        setSummary(nextSummary)
        setLogs(nextLogs)
        setError(null)
      } catch (cause) {
        if (!isCancelled) setError(`讀不到使用紀錄：${(cause as Error).message}`)
      }
    })()
    return () => {
      isCancelled = true
    }
  }, [page])

  if (error) return <main className="panel usage error">{error}</main>
  if (!summary || !logs) return <main className="panel usage">載入中…</main>

  const pageCount = Math.max(1, Math.ceil(logs.total / PAGE_SIZE))
  const stats = [
    { label: '問答數', value: String(summary.total) },
    { label: '失敗率', value: formatRate({ part: summary.errors, total: summary.total }) },
    { label: '找不到答案', value: formatRate({ part: summary.not_found, total: summary.total }) },
    { label: '耗時 p50', value: formatSeconds(summary.p50_ms) },
    { label: '耗時 p95', value: formatSeconds(summary.p95_ms) },
    {
      label: '平均 token（輸入／輸出）',
      value: formatTokens({ input: summary.average_input_tokens, output: summary.average_output_tokens }),
    },
  ]

  return (
    <main className="panel usage">
      <h2>最近 {SUMMARY_DAYS} 天</h2>
      <dl className="stats">
        {stats.map((stat) => (
          <div key={stat.label}>
            <dt>{stat.label}</dt>
            <dd>{stat.value}</dd>
          </div>
        ))}
      </dl>
      <p className="usage-note">耗時（p50／p95）不含失敗的問答，也不含回答送完後的忠實度檢查；平均 token 只算供應商有回報用量的，也不含檢查。下方每一筆的總耗時含檢查，檢查多花的時間與 token 列在「依據檢查」欄。</p>

      <div className="usage-tables">
        <table>
          <caption>每日問答數</caption>
          <thead>
            <tr>
              <th>日期</th>
              <th className="number">問答數</th>
            </tr>
          </thead>
          <tbody>
            {summary.daily.map((day) => (
              <tr key={day.day}>
                <td>{day.day}</td>
                <td className="number">{day.count}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <table>
          <caption>工具</caption>
          <thead>
            <tr>
              <th>名稱</th>
              <th className="number">呼叫次數</th>
              <th className="number">失敗率</th>
            </tr>
          </thead>
          <tbody>
            {summary.tools.map((tool) => (
              <tr key={tool.name}>
                <td>{tool.name}</td>
                <td className="number">{tool.calls}</td>
                <td className="number">{formatRate({ part: tool.errors, total: tool.calls })}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h2>所有紀錄（共 {logs.total} 筆，新的在前）</h2>
      <div className="usage-logs">
        <table>
          <thead>
            <tr>
              <th>時間</th>
              <th>使用者</th>
              <th>模式</th>
              <th>問題</th>
              <th>結果</th>
              <th>工具</th>
              <th className="number">第一段文字</th>
              <th className="number">總耗時</th>
              <th className="number">LLM 次數</th>
              <th className="number">token</th>
              <th>依據檢查</th>
              <th>模型</th>
            </tr>
          </thead>
          <tbody>
            {logs.items.map((log) => (
              <tr key={`${log.asked_at}-${log.username}`}>
                <td className="nowrap">{new Date(log.asked_at).toLocaleString('zh-TW', { hour12: false })}</td>
                <td className="nowrap">
                  {log.username}（{log.role_label}）
                </td>
                <td className="nowrap">{log.mode === 'agent' ? '助理' : '問答'}</td>
                <td className="question-text">
                  {log.question}
                  {log.rewritten_question && <span className="reason">改寫為：{log.rewritten_question}</span>}
                </td>
                <td>
                  <span className={log.status === 'error' ? 'failed' : undefined}>{STATUS_LABELS[log.status]}</span>
                  {log.error && <span className="reason">{log.error}</span>}
                </td>
                <td>{formatTools(log.tools)}</td>
                <td className="number">{formatSeconds(log.first_text_ms)}</td>
                <td className="number">{formatSeconds(log.total_ms)}</td>
                <td className="number">{log.llm_calls}</td>
                <td className="number">{formatTokens({ input: log.input_tokens, output: log.output_tokens })}</td>
                <td className="nowrap">
                  {formatFaithfulness(log.faithfulness)}
                  {log.faithfulness && (
                    <span className="reason">
                      多花 {formatSeconds(log.faithfulness.ms)}、token{' '}
                      {formatTokens({ input: log.faithfulness.input_tokens, output: log.faithfulness.output_tokens })}
                    </span>
                  )}
                </td>
                <td className="nowrap">{log.model}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <nav className="pages" aria-label="紀錄分頁">
        <button type="button" disabled={page <= 1} onClick={() => setPage(page - 1)}>
          較新
        </button>
        <span>
          第 {page}／{pageCount} 頁
        </span>
        <button type="button" disabled={page >= pageCount} onClick={() => setPage(page + 1)}>
          較舊
        </button>
      </nav>
    </main>
  )
}
