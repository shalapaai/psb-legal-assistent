import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { scenarioNames, scenarios } from '../mocks/catalog'
import { fixtureMode } from '../features/chat/api'
import { apiMode } from '../shared/api/config'
import { sourceCatalog } from '../shared/api/sources'
import { useChat } from '../features/chat/useChat'
import { readHistory } from '../features/chat/history'
import { AnswerCard } from '../features/chat/AnswerCard'
import { followUp } from '../features/chat/follow-up'
import { DocumentViewer } from '../features/document-viewer/DocumentViewer'
import type { SourceReference } from '../features/sources/resolveSource'
import { useSourceContexts } from '../features/sources/useSourceContext'
import type { Answer, Query } from '../shared/contracts'
import { Library } from '../features/library/Library'
import { useDocumentList } from '../features/library/useDocumentList'
import { useServiceStatus } from '../features/service/useServiceStatus'
import { DatePicker } from '../shared/ui/DatePicker'
import { Select } from '../shared/ui/Select'
import type { SelectGroup } from '../shared/ui/Select'
import { formatSourceDate } from '../features/sources/SourceApplicability'
import { useViewport } from './useViewport'

function readRoute(): string | null | false {
  const match = /^#\/documents(?:\/(.+))?$/.exec(window.location.hash)
  if (!match || apiMode !== 'live') return false
  return match[1] ? decodeURIComponent(match[1]) : null
}

const liveExamples = [
  'Какой срок оплаты у Альфы? Номер договора и точное название поставщика не помню.',
  'Спецификация к П-17/2024 подписана ровно 01.10.2024. Она уже подпадает под новый адрес?',
  'Иностранный договор подписываем 22.04.2025. Достаточно только юристов и валютного контроля?',
  'Какой максимальный срок испытания можно установить главному бухгалтеру?',
]

export function App() {
  const [scenario, setScenario] = useState(() => {
    const history = readHistory('lease_answered')
    const saved = history.chats.find(chat => chat.id === history.activeId)?.scenario
    return scenarios.some(item => item.name === saved) ? saved! : 'lease_answered'
  })
  const [draft, setDraft] = useState('')
  const [eventDate, setEventDate] = useState('')
  const [scope, setScope] = useState('')
  const documents = useDocumentList()
  const [service, recheck] = useServiceStatus()
  const scopeGroups: SelectGroup[] = [
    { options: [{ value: '', label: 'Вся база документов' }] },
    { label: 'Документы компании', options: documents.filter(item => item.kind === 'company').map(item => ({ value: item.document_id, label: item.title })) },
    { label: 'Законы', options: documents.filter(item => item.kind === 'law').map(item => ({ value: item.document_id, label: item.title })) },
  ].filter(group => group.options.length > 0)
  const [library, setLibrary] = useState(readRoute)
  const [source, setSource] = useState<{ reference: SourceReference; trigger: HTMLElement; query: Query; answer: Answer } | null>(null)
  const chat = useChat(scenario)
  const sourceContext = useSourceContexts(chat.turns)
  const input = useRef<HTMLTextAreaElement>(null)
  const transcript = useRef<HTMLElement>(null)
  const shell = useViewport()
  const selected = scenarios.find(item => item.name === scenario)!
  const catalog = sourceCatalog()
  const last = chat.turns.at(-1)
  const next = last?.answer ? followUp(last.answer) : null

  useLayoutEffect(() => {
    const field = input.current
    if (!field) return
    const resize = () => {
      field.style.height = '0px'
      const styles = getComputedStyle(field)
      const limit = parseFloat(styles.maxHeight)
      const minimum = parseFloat(styles.minHeight)
      const height = Math.max(minimum, Math.min(field.scrollHeight, limit))
      field.style.height = `${height}px`
      field.style.overflowY = field.scrollHeight > height ? 'auto' : 'hidden'
    }
    resize()
    let width = field.clientWidth
    const observer = new ResizeObserver(() => {
      if (field.clientWidth !== width) {
        width = field.clientWidth
        resize()
      }
    })
    observer.observe(field)
    window.addEventListener('resize', resize)
    window.visualViewport?.addEventListener('resize', resize)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', resize)
      window.visualViewport?.removeEventListener('resize', resize)
    }
  }, [draft])

  // Adapted from Alfa's AskPanel: scroll the transcript, keeping the composer fixed.
  useEffect(() => {
    const list = transcript.current
    if (list) list.scrollTo({ top: list.scrollHeight, behavior: 'auto' })
  }, [chat.turns])

  useEffect(() => {
    const update = () => setLibrary(readRoute())
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])

  function showChat() {
    if (library !== false) window.location.hash = '#/'
  }

  function choose(name: string) {
    chat.reset()
    setSource(null)
    setScenario(name)
    setDraft('')
    setEventDate('')
    setScope('')
    input.current?.focus()
  }

  function askAbout(documentId: string) {
    chat.reset(); setSource(null); setDraft(''); setEventDate(''); setScope(documentId)
    window.location.hash = '#/'
  }

  function submit(text = draft) {
    if (!text.trim() || chat.pending) return
    if (chat.send(text, eventDate || null, scope ? [scope] : [])) setDraft('')
    input.current?.focus()
  }

  function closeSource() {
    const trigger = source?.trigger
    const top = window.scrollY
    setSource(null)
    requestAnimationFrame(() => {
      window.scrollTo(0, top)
      if (trigger?.isConnected) {
        const list = transcript.current, bounds = trigger.getBoundingClientRect()
        if (list) {
          const area = list.getBoundingClientRect()
          if (bounds.top < area.top + 8) list.scrollTop += bounds.top - area.top - 8
          else if (bounds.bottom > area.bottom - 8) list.scrollTop += bounds.bottom - area.bottom + 8
        }
        trigger.focus({ preventScroll: true })
      }
    })
  }

  return <div ref={shell} className={`app-shell ${source ? 'with-document' : ''}`}>
    <aside className="sidebar" aria-label="Рабочая область">
      <a className="brand" href="./" aria-label="ПСБ — главная"><img className="brand-logo" src={`${import.meta.env.BASE_URL}psb-logo.png`} alt="ПСБ" /></a>
      <header className="topbar"><div><h1>Юридический ассистент</h1></div></header>
      <button className="new-chat" onClick={() => { showChat(); chat.reset(); setSource(null); setDraft(''); setEventDate(''); setScope(''); input.current?.focus() }}>Новый диалог</button>
      {apiMode === 'live' && <a className="library-link" href="#/documents" aria-current={library !== false ? 'page' : undefined}>База документов</a>}
      {chat.chats.some(item => item.turns.length) && <nav className="chat-history" aria-label="История чатов">
        <span className="chat-history-label">История</span>
        {chat.chats.filter(item => item.turns.length).map(item => {
          const title = item.turns[0].query.question
          return <div className="chat-history-row" key={item.id}>
            <button className="chat-history-item" aria-current={item.id === chat.activeId ? 'true' : undefined}
              title={title} onClick={() => {
                showChat(); chat.activate(item.id); setScenario(item.scenario); setSource(null); setDraft(''); setEventDate(''); setScope('')
              }}>{title}</button>
            <button className="chat-history-delete" aria-label={`Удалить чат: ${title}`} onClick={() => {
              const active = item.id === chat.activeId
              const next = chat.chats.find(other => other.id !== item.id)
              chat.remove(item.id)
              if (active) { if (next) setScenario(next.scenario); setSource(null); setDraft(''); setEventDate(''); setScope('') }
            }}>×</button>
          </div>
        })}
      </nav>}
      {chat.storageError && <p className="chat-storage-error" role="status">Не удалось сохранить историю в браузере. Текущие чаты доступны до закрытия страницы.</p>}
      {fixtureMode && <div className="scenario-label">Примеры для просмотра</div>}
      {fixtureMode && <nav className="scenario-nav" aria-label="Примеры ответов">
        {scenarios.map(item => <button key={item.name} aria-current={scenario === item.name ? 'true' : undefined}
          onClick={() => choose(item.name)}><span className={`nav-dot dot-${item.answer.status}`} aria-hidden="true" />{scenarioNames[item.name]}</button>)}
      </nav>}

    </aside>
    <div className="workspace">

      {library !== false && <Library documentId={library} onAsk={askAbout} />}
      {library === false && <main ref={transcript} id="main-content" tabIndex={0} aria-label="Диалог" className={`chat-content ${chat.turns.length ? 'has-conversation' : ''}`}>
        {!chat.turns.length && <section className="welcome" aria-labelledby="welcome-title">
          <h2 id="welcome-title">Задайте вопрос по документам компании</h2>
          <p>Договоры, регламенты и статьи законов из базы знаний. У каждого вывода — ссылка на пункт, который можно открыть.</p>
          {fixtureMode ? <div className="selected-example"><span className="example-label">Выбранный пример: {scenarioNames[scenario]}</span>
            <button className="example-question" onClick={() => { setDraft(selected.query.question); input.current?.focus() }}>{selected.query.question}</button>
          </div> : <div className="example-list" role="group" aria-label="Примеры вопросов">
            {liveExamples.map(question => <button key={question} className="example-card" disabled={apiMode !== 'live'}
              onClick={() => submit(question)}>{question}</button>)}
          </div>}
          {apiMode !== 'live' && <p className="mode-notice" role="note">{fixtureMode
            ? 'Ответы подготовлены заранее. Выберите пример: текст вопроса не меняет демонстрационный ответ.'
            : 'Сервис ответов ещё не подключён. Демонстрационные ответы отключены.'}</p>}
        </section>}
        <div className="conversation" aria-label="Текущий диалог" aria-live="polite" aria-relevant="additions text">
          {chat.turns.map((turn, index) => <section className="turn" key={turn.query.request_id}>
            <div className="user-message"><p>{turn.query.question}</p>
              {turn.query.document_ids.length > 0 && <small>Только: {documents.find(item => item.document_id === turn.query.document_ids[0])?.title ?? 'выбранный документ'}</small>}
              {turn.query.event_date && <small>Дата события: {formatSourceDate(turn.query.event_date)}</small>}</div>
            {turn.state === 'loading' && <div className="loading-state" role="status"><span className="loading-dots" aria-hidden="true">•••</span><div>{fixtureMode ? 'Готовим демонстрационный ответ' : 'Ищем положения и готовим ответ'}<small>Обычно 10–30 секунд</small></div><button onClick={chat.cancel}>Отменить</button></div>}
            {turn.state === 'cancelled' && <div className="cancelled-state">Ожидание отменено. Вопрос сохранён.{index === chat.turns.length - 1 && <button className="text-action" onClick={() => chat.retry(turn.query.request_id)}>Повторить вопрос</button>}</div>}
            {turn.answer && <AnswerCard answer={turn.answer} isCurrent={index === chat.turns.length - 1}
              sourceContext={sourceContext(turn.query, turn.answer)}
              retry={() => chat.retry(turn.query.request_id)} continueChat={() => input.current?.focus()}
              openSource={(reference, trigger) => setSource({ reference, trigger, query: turn.query, answer: turn.answer! })} />}
          </section>)}
        </div>
      </main>}
      {library === false && <footer className="composer-area">
        {service === 'no-model' && <p className="service-notice" role="status">Модель не подключена: на сервере не заданы LLM_BASE_URL, LLM_API_KEY и LLM_MODEL. Документы доступны, но вопросы пока не работают.</p>}
        {service === 'unreachable' && <p className="service-notice" role="status">Сервис ответов не отвечает. Проверьте, что API запущен. <button type="button" className="text-action" onClick={recheck}>Проверить снова</button></p>}
        <form className="composer" onSubmit={event => { event.preventDefault(); submit() }}>
        <label className="sr-only" htmlFor="question">Ваш юридический вопрос</label>
        <textarea ref={input} id="question" rows={2} maxLength={12000} placeholder={next?.placeholder ?? 'Задайте юридический вопрос…'} value={draft}
          onChange={event => setDraft(event.target.value)} onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
              event.preventDefault(); submit()
            }
          }} />
        <div className="composer-bottom">
          {apiMode === 'live' && <div className="composer-options">
            <div className="option"><span className="option-label" id="scope-label">Где искать</span>
              <Select labelledBy="scope-label" value={scope} onChange={setScope} groups={scopeGroups} /></div>
            <div className="option"><label className="option-label" htmlFor="event-date">Дата события</label>
              <DatePicker inputId="event-date" value={eventDate} onChange={setEventDate} /></div>
          </div>}
          <button className="send-button" type="submit" disabled={!draft.trim() || chat.pending || service === 'no-model'} aria-label="Отправить вопрос">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <polyline points="9 10 4 15 9 20" /><path d="M20 4v7a4 4 0 0 1-4 4H4" /></svg></button></div>
      </form></footer>}
    </div>
    {source && <DocumentViewer source={source.reference} documents={catalog.documents}
      passages={catalog.passages} state={sourceContext(source.query, source.answer)} close={closeSource} />}
  </div>
}
