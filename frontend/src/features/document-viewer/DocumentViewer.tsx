import { Fragment, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { Document, Passage } from '../../shared/contracts'
import { resolveSource, type SourceReference } from '../sources/resolveSource'
import { SourceApplicability, SourceDates, sourceApplicabilitySummary } from '../sources/SourceApplicability'
import type { ContextState } from '../sources/useSourceContext'
import { documentPieces, quoteContext, type ContextKind } from './quoteContext'
import './document-viewer.css'

const legendLabels: Record<ContextKind | 'selected', string> = {
  selected: 'Основание', parent: 'Родительский пункт',
  condition: 'Условия и исключения', editorial: 'Редакционные пометки',
}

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
  const previousFocus = useRef<HTMLElement | null>(null)
  const id = useId()
  const result = useMemo(() => resolveSource(source, documents, passages), [source, documents, passages])
  const [metadataOpen, setMetadataOpen] = useState(() => !mobile)
  const pieces = useMemo(() => {
    if (result.status !== 'ready') return []
    const start = Array.from(result.before).length
    const end = start + Array.from(result.selected).length
    return documentPieces(result.document.text, start, end, quoteContext(result.document, start, end))
  }, [result])
  const counts = useMemo(() => {
    const value: Record<ContextKind, number> = { parent: 0, condition: 0, editorial: 0 }
    for (const piece of pieces) if (piece.kind in value) value[piece.kind as ContextKind]++
    return value
  }, [pieces])
  const jump = (kind: ContextKind | 'selected') => {
    const container = scroll.current, anchor = mark.current
    if (!container) return
    const elements = kind === 'selected' ? [anchor].filter(Boolean) as HTMLElement[]
      : Array.from(container.querySelectorAll<HTMLElement>(`[data-context="${kind}"]`))
    const origin = anchor?.offsetTop ?? 0
    const target = elements.sort((a, b) => Math.abs(a.offsetTop - origin) - Math.abs(b.offsetTop - origin))[0]
    if (!target) return
    container.scrollTop += target.getBoundingClientRect().top - container.getBoundingClientRect().top
      - container.clientHeight / 3
  }

  useEffect(() => {
    const media = window.matchMedia('(max-width: 1179px)')
    const update = () => setMobile(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])

  useEffect(() => {
    const element = dialog.current!
    const previous = previousFocus.current
    if (element.open) element.close()
    if (mobile) element.showModal()
    else element.show()
    ;(previous?.checkVisibility() ? previous : closeButton.current)?.focus({ preventScroll: true })
    return () => {
      previousFocus.current = element.contains(document.activeElement) ? document.activeElement as HTMLElement : null
      if (element.open) element.close()
    }
  }, [mobile, result])

  useLayoutEffect(() => {
    const container = scroll.current, target = mark.current
    if (!container || !target) return
    let moved = false, top = 0, ratio = 0
    let width = container.clientWidth, height = container.clientHeight
    const align = () => {
      width = container.clientWidth; height = container.clientHeight
      if (moved) container.scrollTop = ratio * (container.scrollHeight - height)
      else container.scrollTop += target.getBoundingClientRect().top - container.getBoundingClientRect().top
        - height / 2 + Math.min(target.clientHeight, height) / 2
      top = container.scrollTop
    }
    const remember = () => {
      // Ignore layout changes until ResizeObserver restores the reading position.
      if (container.clientWidth !== width || container.clientHeight !== height) return
      if (Math.abs(container.scrollTop - top) > 1) {
        moved = true
        ratio = container.scrollTop / Math.max(1, container.scrollHeight - height)
        top = container.scrollTop
      }
    }
    align()
    const observer = new ResizeObserver(align)
    observer.observe(container)
    container.addEventListener('scroll', remember)
    return () => { observer.disconnect(); container.removeEventListener('scroll', remember) }
  }, [result])

  return <dialog ref={dialog} className="document-panel" aria-modal={mobile} aria-labelledby={`${id}-title`}
    onCancel={event => { event.preventDefault(); close() }}
    onKeyDown={event => {
      if (event.key === 'Escape') { event.preventDefault(); close(); return }
      if (!mobile || event.key !== 'Tab') return
      const elements = Array.from(dialog.current!.querySelectorAll<HTMLElement>('button:not([disabled]), [href], summary, [tabindex]'))
        .filter(element => element.tabIndex >= 0 && element.checkVisibility())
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
      <details className="document-details" open={metadataOpen} onToggle={event => setMetadataOpen(event.currentTarget.open)}>
        <summary><span>{sourceApplicabilitySummary(result.document, state).title}</span><small>Даты и сведения об источнике</small></summary>
        <div className="document-context" tabIndex={0} role="region" aria-label="Сведения о документе">
          <p className="document-full-title">{result.document.title}</p>
          <p className="document-full-locator">Выбранное основание: {result.passage.locator ?? 'Подтверждающий фрагмент'}</p>
          <p className="document-file">Файл корпуса: {result.document.source_name}</p>
          <SourceApplicability document={result.document} state={state} />
          <SourceDates document={result.document} />
          {result.document.applicability && <details className="document-applicability"><summary>Условия применения из документа</summary><p>{result.document.applicability}</p></details>}
        </div>
      </details>
      <div className="document-selection"><span aria-hidden="true">⌖</span><span className="document-selected-locator">Выбрано: {result.passage.locator ?? 'Подтверждающий фрагмент'}</span></div>
      {(counts.parent + counts.condition + counts.editorial) > 0 &&
        <div className="document-legend" role="group" aria-label="Контекст основания в тексте">
          {(['selected', 'parent', 'condition', 'editorial'] as const)
            .filter(kind => kind === 'selected' || counts[kind] > 0)
            .map(kind => <button type="button" key={kind} className={`legend-item legend-${kind}`}
              onClick={() => jump(kind)}>{legendLabels[kind]}{kind === 'condition' || kind === 'editorial'
                ? ` · ${counts[kind]}` : ''}</button>)}
        </div>}
      <div className="document-scroll" ref={scroll} tabIndex={0} aria-label="Полный текст документа">
        <pre className="document-text">{pieces.map((piece, index) => piece.kind === 'selected'
          ? <mark key={index} ref={mark}>{piece.text}</mark>
          : piece.kind === 'plain' ? <Fragment key={index}>{piece.text}</Fragment>
          : <span key={index} className={`context-${piece.kind}`} data-context={piece.kind}>{piece.text}</span>)}</pre>
      </div>
      <footer className="document-footer">Полный исходный текст · TXT<span>Выделено основание ответа</span></footer>
    </> : <div className="document-error" role="alert"><span aria-hidden="true">ⓘ</span><p>{result.message}</p>
      <button className="action-button" onClick={close}>Вернуться к ответу</button></div>}
  </dialog>
}
