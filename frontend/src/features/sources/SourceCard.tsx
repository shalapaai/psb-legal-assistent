import { sourceCatalog } from '../../shared/api/sources'
import { resolveSource, type SourceReference } from './resolveSource'
import { SourceApplicability } from './SourceApplicability'
import type { ContextState } from './useSourceContext'

export function SourceCard({ source, state, number, id, expanded, toggle, open }: {
  source: SourceReference
  state: ContextState
  number: number
  id: string
  expanded: boolean
  toggle: () => void
  open: (source: SourceReference, trigger: HTMLElement) => void
}) {
  const catalog = sourceCatalog()
  const result = resolveSource(source, catalog.documents, catalog.passages)
  return <div className="source-card" id={id}>
    <button className="source-toggle" aria-expanded={expanded} aria-controls={`${id}-quote`} onClick={toggle}>
      <span className="source-number">{number}</span>
      <span className="source-title">{result.status === 'ready' ? result.document.title : 'Источник недоступен'}
        {result.status === 'ready' && <small>{result.passage.locator ?? 'Фрагмент документа'} · {result.document.version_label ? result.document.version_label : 'Редакция не обозначена'}</small>}
      </span><span className="source-chevron" aria-hidden="true">{expanded ? '−' : '+'}</span>
    </button>
    {result.status === 'ready' && <SourceApplicability document={result.document} state={state} compact />}
    {expanded && (result.status === 'ready'
      ? <blockquote id={`${id}-quote`}>{source.quote}</blockquote>
      : <p id={`${id}-quote`} className="source-unavailable">{result.message}</p>)}
    <button className="open-document" onClick={event => open(source, event.currentTarget)}
      aria-label={`Открыть документ основания ${number}`}>Открыть полный документ <span aria-hidden="true">↗</span></button>
  </div>
}
