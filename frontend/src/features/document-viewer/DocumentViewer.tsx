import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { Document, Passage } from '../../shared/contracts'
import { resolveSource, type SourceReference } from '../sources/resolveSource'
import './document-viewer.css'

function formatDate(value: string | null) {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000-')) return 'Не установлена'
  const parsed = new Date(`${value}T00:00:00Z`)
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value
    ? new Intl.DateTimeFormat('ru-RU', { timeZone: 'UTC' }).format(parsed) : 'Не установлена'
}

export function DocumentViewer({ source, documents, passages, close }: {
  source: SourceReference
  documents: Document[]
  passages: Passage[]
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
    if (scroll.current && mark.current) {
      const container = scroll.current
      const target = mark.current
      container.scrollTop += target.getBoundingClientRect().top - container.getBoundingClientRect().top
        - container.clientHeight / 2 + Math.min(target.clientHeight, container.clientHeight) / 2
    }
    return () => { if (element.open) element.close() }
  }, [mobile, result])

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
      <dl className="document-metadata">
        <div><dt>Редакция</dt><dd>{result.document.version_label ?? 'Редакция не обозначена'}</dd></div>
        <div><dt>Дата подписания</dt><dd>{formatDate(result.document.signed_at)}</dd></div>
        <div><dt>Начало действия</dt><dd>{formatDate(result.document.valid_from)}</dd></div>
        <div><dt>Окончание действия</dt><dd>{formatDate(result.document.valid_to)}{result.document.valid_to && ' (не включая дату)'}</dd></div>
        <div><dt>Дата выгрузки</dt><dd>{formatDate(result.document.snapshot_date)}</dd></div>
      </dl>
      {result.document.applicability && <details className="document-applicability"><summary>Условия применения из документа</summary><p>{result.document.applicability}</p></details>}
      <div className="document-selection"><span aria-hidden="true">⌖</span> Выбрано: {result.passage.locator ?? 'Подтверждающий фрагмент'}</div>
      <div className="document-scroll" ref={scroll} tabIndex={0} aria-label="Полный текст документа">
        <pre className="document-text">{result.before}<mark ref={mark}>{result.selected}</mark>{result.after}</pre>
      </div>
      <footer className="document-footer">Полный исходный текст · TXT<span>Выделено основание ответа</span></footer>
    </> : <div className="document-error" role="alert"><span aria-hidden="true">ⓘ</span><p>{result.message}</p>
      <button className="action-button" onClick={close}>Вернуться к ответу</button></div>}
  </dialog>
}
