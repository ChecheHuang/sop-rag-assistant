import { useRef, useState } from 'react'
import { AUDIENCES, audienceLabel, can, MANAGE_DOCUMENTS, VIEW_USAGE } from '../lib/roles'
import type { DocumentInfo, User } from '../types'

const ACCEPT = '.pdf,.docx,.xlsx,.md,.markdown,.txt'

const FORMAT_LABELS: Record<string, string> = {
  pdf: 'PDF',
  docx: 'Word',
  xlsx: 'Excel',
  md: 'Markdown',
  txt: '文字',
}

type UploadStatus = {
  filename: string
  state: 'uploading' | 'done' | 'error'
  message?: string
}

type Props = {
  user: User
  documents: DocumentInfo[]
  isUsageOpen: boolean
  onToggleUsage: () => void
  onLogout: () => void
  onUpload: (upload: { file: File; allowedRoles: string[] }) => Promise<void>
  onDelete: (document: DocumentInfo) => Promise<void>
}

export function DocumentPanel({
  user,
  documents,
  isUsageOpen,
  onToggleUsage,
  onLogout,
  onUpload,
  onDelete,
}: Props) {
  const canManage = can(user, MANAGE_DOCUMENTS)
  const [audienceIndex, setAudienceIndex] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const [isDragging, setIsDragging] = useState(false)
  const [uploads, setUploads] = useState<UploadStatus[]>([])

  const updateUpload = (filename: string, patch: Partial<UploadStatus>) =>
    setUploads((current) => current.map((u) => (u.filename === filename ? { ...u, ...patch } : u)))

  // 逐一上傳：後端向量化吃 CPU，同時丟好幾個檔案只會互相拖慢
  const uploadFiles = async (files: File[]) => {
    setUploads(files.map((file) => ({ filename: file.name, state: 'uploading' })))
    await files.reduce(async (previous, file) => {
      await previous
      try {
        await onUpload({ file, allowedRoles: AUDIENCES[audienceIndex].roles })
        updateUpload(file.name, { state: 'done' })
      } catch (error) {
        updateUpload(file.name, {
          state: 'error',
          message: (error as Error).message,
        })
      }
    }, Promise.resolve())
  }

  return (
    <aside className="panel documents">
      <div className="user-bar">
        <div>
          <strong>{user.display_name}</strong>
          <span>{user.role_label}</span>
        </div>
        <div className="user-actions">
          {can(user, VIEW_USAGE) && (
            <button type="button" onClick={onToggleUsage}>
              {isUsageOpen ? '回到問答' : '使用紀錄'}
            </button>
          )}
          <button type="button" onClick={onLogout}>
            登出
          </button>
        </div>
      </div>
      <h2>文件</h2>
      {canManage && (
        <>
          <div
            className={`dropzone${isDragging ? ' dragging' : ''}`}
            role="button"
            tabIndex={0}
            onClick={() => inputRef.current?.click()}
            onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && inputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault()
              setIsDragging(true)
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => {
              e.preventDefault()
              setIsDragging(false)
              uploadFiles([...e.dataTransfer.files])
            }}
          >
            <strong>拖曳檔案到這裡，或點擊選擇</strong>
            <span>PDF、Word、Excel、Markdown、純文字；同檔名會取代舊版</span>
            <input
              ref={inputRef}
              type="file"
              accept={ACCEPT}
              multiple
              hidden
              onChange={(e) => {
                uploadFiles([...(e.target.files ?? [])])
                e.target.value = ''
              }}
            />
          </div>
          <label className="audience">
            誰看得到接下來上傳的文件
            <select value={audienceIndex} onChange={(e) => setAudienceIndex(Number(e.target.value))}>
              {AUDIENCES.map((audience, index) => (
                <option key={audience.label} value={index}>
                  {audience.label}
                </option>
              ))}
            </select>
          </label>
        </>
      )}

      {uploads.length > 0 && (
        <ul className="uploads" aria-live="polite">
          {uploads.map((u) => (
            <li key={u.filename} className={`upload ${u.state}`}>
              <span className="name">{u.filename}</span>
              <span className="state">
                {u.state === 'uploading' ? '處理中…' : u.state === 'done' ? '完成' : u.message}
              </span>
            </li>
          ))}
        </ul>
      )}

      {documents.length === 0 ? (
        <p className="empty">
          {canManage ? '還沒有文件。先上傳一份 SOP，再到右邊提問。' : '還沒有你看得到的文件，請文件管理員上傳。'}
        </p>
      ) : (
        <ul className="document-list">
          {documents.map((doc) => (
            <li key={doc.id}>
              <div>
                <span className="name" title={doc.filename}>
                  {doc.filename}
                </span>
                <span className="meta">
                  {FORMAT_LABELS[doc.format] ?? doc.format}・{doc.chunk_count} 個切塊
                </span>
                {doc.allowed_roles && <span className="restricted">{audienceLabel(doc.allowed_roles)}</span>}
              </div>
              {canManage && (
                <button
                  type="button"
                  className="icon-button"
                  aria-label={`刪除 ${doc.filename}`}
                  title="刪除"
                  onClick={() => window.confirm(`確定刪除「${doc.filename}」？`) && onDelete(doc)}
                >
                  ✕
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </aside>
  )
}
