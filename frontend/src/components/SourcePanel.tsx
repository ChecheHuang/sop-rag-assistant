import type { Citation } from '../types'

type Props = {
  citation: Citation | null
  onClose: () => void
}

export function SourcePanel({ citation, onClose }: Props) {
  if (!citation) {
    return (
      <aside className="panel source empty-source">
        <p>點回答中的編號，在這裡看原文段落。</p>
      </aside>
    )
  }
  return (
    <aside className="panel source" aria-label="引用原文">
      <header>
        <div>
          <span className="cite">{citation.number}</span>
          <h2>{citation.filename}</h2>
          {citation.location && <p className="location">{citation.location}</p>}
        </div>
        <button type="button" className="icon-button" aria-label="關閉原文" onClick={onClose}>
          ✕
        </button>
      </header>
      <pre className="source-content">{citation.content}</pre>
    </aside>
  )
}
