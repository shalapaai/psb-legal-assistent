import { useEffect, useState } from 'react'
import type { Document } from '../../shared/contracts'
import { loadDocument, loadDocumentList, type DocumentSummary } from '../../shared/api/library'
import { SourceDates } from '../sources/SourceApplicability'
import { documentKind } from '../sources/SourceCard'
import './library.css'

type Loaded<T> = { status: 'loading' } | { status: 'error' } | { status: 'ready'; value: T }

function useLoaded<T>(load: (signal: AbortSignal) => Promise<T>, key: string, attempt: number): Loaded<T> {
  const [state, setState] = useState<{ key: string; result: Loaded<T> }>({ key, result: { status: 'loading' } })
  useEffect(() => {
    const controller = new AbortController()
    setState({ key, result: { status: 'loading' } })
    load(controller.signal)
      .then(value => setState({ key, result: { status: 'ready', value } }))
      .catch(() => { if (!controller.signal.aborted) setState({ key, result: { status: 'error' } }) })
    return () => controller.abort()
  }, [key, attempt])
  return state.key === key ? state.result : { status: 'loading' }
}

function Failure({ what, retry }: { what: string; retry: () => void }) {
  return <p className="library-state" role="alert">Не удалось загрузить {what}. <button className="text-action" onClick={retry}>Повторить</button></p>
}

function details(document: DocumentSummary): string {
  return [documentKind(document), document.version_label, document.valid_to ? 'утратил силу' : null]
    .filter(Boolean).join(' · ')
}

function List() {
  const [attempt, setAttempt] = useState(0)
  const list = useLoaded(loadDocumentList, 'list', attempt)
  if (list.status === 'loading') return <p className="library-state" role="status">Загружаем список документов…</p>
  if (list.status === 'error') return <Failure what="список документов" retry={() => setAttempt(n => n + 1)} />
  const groups: [string, DocumentSummary[]][] = [
    ['Документы компании', list.value.filter(item => item.kind === 'company')],
    ['Законы', list.value.filter(item => item.kind === 'law')],
  ]
  return <>
    <h2>База документов</h2>
    <p className="library-lead">Всё, на что опирается ассистент. Откройте документ, чтобы прочитать его целиком.</p>
    {groups.map(([title, items]) => items.length > 0 && <section key={title} className="library-group" aria-label={title}>
      <h3>{title} <span>{items.length}</span></h3>
      <ul>{items.map(item => <li key={item.document_id}>
        <a href={`#/documents/${encodeURIComponent(item.document_id)}`}>{item.title}<small>{details(item)}</small></a>
      </li>)}</ul>
    </section>)}
  </>
}

function Reader({ id, onAsk }: { id: string; onAsk: (id: string) => void }) {
  const [attempt, setAttempt] = useState(0)
  const document = useLoaded<Document>(signal => loadDocument(id, signal), id, attempt)
  return <>
    <a className="library-back" href="#/documents">Все документы</a>
    {document.status === 'loading' && <p className="library-state" role="status">Загружаем документ…</p>}
    {document.status === 'error' && <Failure what="документ" retry={() => setAttempt(n => n + 1)} />}
    {document.status === 'ready' && <article aria-label={document.value.title}>
      <h2>{document.value.title}</h2>
      <p className="library-kind">{documentKind(document.value)}{document.value.valid_to ? " · утратил силу" : ""}</p>
      <SourceDates document={document.value} compact />
      {document.value.applicability && <p className="library-applicability">{document.value.applicability}</p>}
      <p className="library-actions">
        <button className="action-button" onClick={() => onAsk(id)}>Спросить по этому документу</button>
        <a className="library-original" href={`/api/documents/${encodeURIComponent(id)}/original`} target="_blank" rel="noreferrer">Открыть исходный текст</a>
      </p>
      <pre className="library-text" tabIndex={0} aria-label="Полный текст документа">{document.value.text}</pre>
    </article>}
  </>
}

export function Library({ documentId, onAsk }: { documentId: string | null; onAsk: (id: string) => void }) {
  return <main id="main-content" className="library" aria-label="База документов">
    {documentId ? <Reader id={documentId} onAsk={onAsk} /> : <List />}
  </main>
}
