import type { Confirmation, WorkOrderDraft } from '../types'

const PRIORITY_LABELS: Record<string, string> = {
  normal: '一般',
  urgent: '緊急',
}

type Props = {
  draft: WorkOrderDraft
  confirmation: Confirmation
  onConfirm: () => void
  onCancel: () => void
}

/** 助理準備好的維修單草稿：寫入是改不回來的動作，最後一步由人按下確認。 */
export function DraftCard({ draft, confirmation, onConfirm, onCancel }: Props) {
  const isWaiting = confirmation.state === 'pending' || confirmation.state === 'failed'

  return (
    <section className={`draft ${confirmation.state}`} aria-label="維修單草稿">
      <h3>維修單草稿</h3>
      <dl>
        <dt>機台</dt>
        <dd>{draft.machine_id}</dd>
        <dt>優先度</dt>
        <dd>{PRIORITY_LABELS[draft.priority] ?? draft.priority}</dd>
        <dt>異常描述</dt>
        <dd>{draft.description}</dd>
      </dl>
      {confirmation.state === 'failed' && (
        <p className="error" role="alert">
          {confirmation.message}
        </p>
      )}
      {isWaiting && (
        <div className="draft-actions">
          <button type="button" className="primary" onClick={onConfirm}>
            確認開單
          </button>
          <button type="button" onClick={onCancel}>
            取消
          </button>
        </div>
      )}
      <p className="draft-status" aria-live="polite">
        {confirmation.state === 'creating' && '開單中…'}
        {confirmation.state === 'created' && `已建立 ${confirmation.orderNo}`}
        {confirmation.state === 'cancelled' && '已取消，沒有開單'}
      </p>
    </section>
  )
}
