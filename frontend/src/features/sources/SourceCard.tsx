import type { Document } from '../../shared/contracts'
import { sourceCatalog } from '../../shared/api/sources'
import { resolveSource, type SourceReference } from './resolveSource'
import { SourceApplicability, applicabilityMatters } from './SourceApplicability'
import type { ContextState } from './useSourceContext'

export function documentKind(document: Pick<Document, 'kind' | 'title'>): string {
  if (document.kind === 'law') return 'Закон'
  const title = document.title.trim()
  if (/^доп/i.test(title)) return 'Доп. соглашение'
  if (/^договор/i.test(title)) return 'Договор'
  if (/^регламент/i.test(title)) return 'Регламент'
  if (/^письмо/i.test(title)) return 'Письмо'
  if (/^служебн/i.test(title)) return 'Служебная записка'
  return 'Документ компании'
}

export function shortLocator(locator: string | null, document: Document): string | null {
  if (!locator) return null
  const clause = /п\.\s*\d+(?:\.\d+)*$/.exec(locator)
  if (clause) return clause[0]
  return document.kind === 'company' && locator.length <= 48 ? locator : null
}

export function SourceCard({ source, state, number, id, open }: {
  source: SourceReference
  state: ContextState
  number: number
  id: string
  open: (source: SourceReference, trigger: HTMLElement) => void
}) {
  const catalog = sourceCatalog()
  const result = resolveSource(source, catalog.documents, catalog.passages)
  if (result.status !== 'ready') return <div className="source-card source-card-unavailable" id={id}>
    <div className="source-head"><span className="source-number">{number}</span>
      <span className="source-title">Источник недоступен</span></div>
    <p className="source-unavailable">{result.message}</p>
  </div>
  const { document, passage } = result
  const details = [documentKind(document), shortLocator(passage.locator, document), document.version_label,
    document.valid_to ? 'утратил силу' : null].filter(Boolean)
  return <div className="source-card" id={id}>
    <div className="source-head">
      <span className="source-number">{number}</span>
      <span className="source-title">{document.title}<small>{details.join(' · ')}</small></span>
    </div>
    <blockquote id={`${id}-quote`}>{source.quote}</blockquote>
    {applicabilityMatters(document, state) && <SourceApplicability document={document} state={state} compact />}
    <button className="open-document" onClick={event => open(source, event.currentTarget)}
      aria-label={`Открыть документ основания ${number}`}>Открыть документ</button>
  </div>
}
