import { useRef, useState } from 'react'
import type { DocumentInfo } from '../types'

const ACCEPT = '.pdf,.docx,.xlsx,.md,.markdown,.txt'

const FORMAT_LABELS: Record<string, string> = {
  pdf: 'PDF',
  docx: 'Word',
  xlsx: 'Excel',
  md: 'Markdown',
  txt: '文字',
}

type UploadStatus = { filename: string; state: 'uploading' | 'done' | 'error'; message?: string }

type Props = {
  documents: DocumentInfo[]
  onUpload: (file: File) => Promise<void>
  onDelete: (document: DocumentInfo) => Promise<void>
}

export function DocumentPanel({ documents, onUpload, onDelete }: Props) {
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
        await onUpload(file)
        updateUpload(file.name, { state: 'done' })
      } catch (error) {
        updateUpload(file.name, { state: 'error', message: (error as Error).message })
      }
    }, Promise.resolve())
  }

  return (
    <aside className="panel documents">
      <h2>文件</h2>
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
        <p className="empty">還沒有文件。先上傳一份 SOP，再到右邊提問。</p>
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
              </div>
              <button
                type="button"
                className="icon-button"
                aria-label={`刪除 ${doc.filename}`}
                title="刪除"
                onClick={() => window.confirm(`確定刪除「${doc.filename}」？`) && onDelete(doc)}
              >
                ✕
              </button>
            </li>
          ))}
        </ul>
      )}
    </aside>
  )
}
