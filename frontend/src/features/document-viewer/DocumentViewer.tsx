import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { Document, Passage } from '../../shared/contracts'
import { resolveSource, type SourceReference } from '../sources/resolveSource'
import { SourceApplicability, SourceDates } from '../sources/SourceApplicability'
import type { ContextState } from '../sources/useSourceContext'
import './document-viewer.css'

export function DocumentViewer({ source, documents, passages, state, close }: {
  source: SourceReference
  documents: Document[]
  passages: Passage[]
  state: ContextState
  close: () => void
}) {
  const [mobile, setMobile] = useState(() => window.matchMedia('(max-width: 1179px)').matches)
  const dialog = useRef<HTMLDialogElement>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const mark = useRef<HTMLElement>(null)
  const closeButton = useRef<HTMLButtonElement>(null)
  const id = useId()
  const result = useMemo(() => resolveSource(source, documents, passages), [source, documents, passages])

  useEffect(() => {
    const media = window.matchMedia('(max-width: 1179px)')
    const update = () => setMobile(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])

  useEffect(() => {
    const element = dialog.current!
    if (element.open) element.close()
    if (mobile) element.showModal()
    else element.show()
    closeButton.current?.focus({ preventScroll: true })
    return () => { if (element.open) element.close() }
  }, [mobile, result])

  const context = state.status === 'ready' ? state.context : null
  useEffect(() => {
    if (scroll.current && mark.current) {
      const container = scroll.current
      const target = mark.current
      container.scrollTop += target.getBoundingClientRect().top - container.getBoundingClientRect().top
        - container.clientHeight / 2 + Math.min(target.clientHeight, container.clientHeight) / 2
    }
  }, [mobile, result, state.status, context])

  return <dialog ref={dialog} className="document-panel" aria-modal={mobile} aria-labelledby={`${id}-title`}
    onCancel={event => { event.preventDefault(); close() }}
    onKeyDown={event => {
      if (event.key === 'Escape') { event.preventDefault(); close(); return }
      if (!mobile || event.key !== 'Tab') return
      const elements = Array.from(dialog.current!.querySelectorAll<HTMLElement>('button:not([disabled]), [href], [tabindex="0"]'))
        .filter(element => element.getClientRects().length > 0)
      const first = elements[0]
      const last = elements[elements.length - 1]
      if ((event.shiftKey && document.activeElement === first) || (!event.shiftKey && document.activeElement === last)) {
        event.preventDefault()
        ;(event.shiftKey ? last : first)?.focus()
      }
    }}>
    <header className="document-heading"><div><span className="eyebrow">ПРОВЕРКА ОСНОВАНИЯ</span>
      <h2 id={`${id}-title`}>{result.status === 'ready' ? result.document.title : 'Источник недоступен'}</h2></div>
      <button ref={closeButton} className="close-document" onClick={close} aria-label="Закрыть документ">×</button>
    </header>
    {result.status === 'ready' ? <>
      <p className="document-file">Файл корпуса: {result.document.source_name}</p>
      <div className="document-context">
        <SourceApplicability document={result.document} state={state} />
        <SourceDates document={result.document} />
        {result.document.applicability && <details className="document-applicability"><summary>Условия применения из документа</summary><p>{result.document.applicability}</p></details>}
      </div>
      <div className="document-selection"><span aria-hidden="true">⌖</span> Выбрано: {result.passage.locator ?? 'Подтверждающий фрагмент'}</div>
      <div className="document-scroll" ref={scroll} tabIndex={0} aria-label="Полный текст документа">
        <pre className="document-text">{result.before}<mark ref={mark}>{result.selected}</mark>{result.after}</pre>
      </div>
      <footer className="document-footer">Полный исходный текст · TXT<span>Выделено основание ответа</span></footer>
    </> : <div className="document-error" role="alert"><span aria-hidden="true">ⓘ</span><p>{result.message}</p>
      <button className="action-button" onClick={close}>Вернуться к ответу</button></div>}
  </dialog>
}
