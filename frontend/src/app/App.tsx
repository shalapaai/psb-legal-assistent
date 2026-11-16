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
import { useViewport } from './useViewport'

export function App() {
  const [scenario, setScenario] = useState(() => {
    const history = readHistory('lease_answered')
    const saved = history.chats.find(chat => chat.id === history.activeId)?.scenario
    return scenarios.some(item => item.name === saved) ? saved! : 'lease_answered'
  })
  const [draft, setDraft] = useState('')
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

  function choose(name: string) {
    chat.reset()
    setSource(null)
    setScenario(name)
    setDraft('')
    input.current?.focus()
  }

  function submit() {
    if (!draft.trim() || chat.pending) return
    if (chat.send(draft)) setDraft('')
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
      <button className="new-chat" onClick={() => { chat.reset(); setSource(null); setDraft(''); input.current?.focus() }}><span aria-hidden="true">＋</span> Новый диалог</button>
      {chat.chats.some(item => item.turns.length) && <nav className="chat-history" aria-label="История чатов">
        <span className="chat-history-label">ИСТОРИЯ ЧАТОВ</span>
        {chat.chats.filter(item => item.turns.length).map(item => {
          const title = item.turns[0].query.question
          return <div className="chat-history-row" key={item.id}>
            <button className="chat-history-item" aria-current={item.id === chat.activeId ? 'true' : undefined}
              title={title} onClick={() => {
                chat.activate(item.id); setScenario(item.scenario); setSource(null); setDraft('')
              }}>{title}</button>
            <button className="chat-history-delete" aria-label={`Удалить чат: ${title}`} onClick={() => {
              const active = item.id === chat.activeId
              const next = chat.chats.find(other => other.id !== item.id)
              chat.remove(item.id)
              if (active) { if (next) setScenario(next.scenario); setSource(null); setDraft('') }
            }}>×</button>
          </div>
        })}
      </nav>}
      {chat.storageError && <p className="chat-storage-error" role="status">Не удалось сохранить историю в браузере. Текущие чаты доступны до закрытия страницы.</p>}
      {fixtureMode && <div className="scenario-label">ПРИМЕРЫ ДЛЯ ПРОСМОТРА</div>}
      {fixtureMode && <nav className="scenario-nav" aria-label="Примеры ответов">
        {scenarios.map(item => <button key={item.name} aria-current={scenario === item.name ? 'true' : undefined}
          onClick={() => choose(item.name)}><span className={`nav-dot dot-${item.answer.status}`} aria-hidden="true" />{scenarioNames[item.name]}</button>)}
      </nav>}

    </aside>
    <div className="workspace">

      <main ref={transcript} id="main-content" tabIndex={0} aria-label="Диалог" className={`chat-content ${chat.turns.length ? 'has-conversation' : ''}`}>
        {!chat.turns.length && <section className="welcome" aria-labelledby="welcome-title">
          <div className="welcome-emblem" aria-hidden="true"><svg width="32" height="32" viewBox="0 0 32 32" fill="none">
            <g stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
              <path d="M16 7v19M10 27h12M6 10h20" />
              <circle cx="16" cy="5" r="2" />
              <path d="m7 10-4 10h8L7 10Zm18 0-4 10h8l-4-10Z" />
              <path d="M3 20c.6 2 2 3 4 3s3.4-1 4-3M21 20c.6 2 2 3 4 3s3.4-1 4-3" />
            </g>
          </svg></div>
          <span className="eyebrow">ПОЛОЖЕНИЯ. ОСНОВАНИЯ. ВЫВОДЫ.</span>
          <h2 id="welcome-title">Разберём ваш<br />юридический вопрос.</h2>
          <p>Условия договоров, внутренние регламенты и нормы права.<br className="desktop-break" /> Ответы с положениями, которые можно проверить.</p>
          <div className="selected-example"><span className="example-label">{fixtureMode ? 'ВЫБРАННЫЙ ПРИМЕР' : 'ПРИМЕР ВОПРОСА'}</span><h3>{fixtureMode ? scenarioNames[scenario] : 'Условия договора аренды'}</h3>
            <button className="example-question" onClick={() => { setDraft(selected.query.question); input.current?.focus() }}>{selected.query.question}<span aria-hidden="true">↗</span></button>
          </div>
      <div className="mode-notice" role="note"><span aria-hidden="true">ⓘ</span>
        {fixtureMode ? 'Ответы подготовлены заранее. Выберите пример: текст вопроса не меняет демонстрационный ответ.' : apiMode === 'live' ? 'Ответы формируются по предоставленной базе знаний. Проверяйте основания и применимость документов.' : 'Сервис ответов ещё не подключён. Демонстрационные ответы отключены.'}</div>
        </section>}
        <div className="conversation" aria-label="Текущий диалог" aria-live="polite" aria-relevant="additions text">
          {chat.turns.map((turn, index) => <section className="turn" key={turn.query.request_id}>
            <div className="user-message"><p>{turn.query.question}</p></div>
            {turn.state === 'loading' && <div className="loading-state" role="status"><span className="loading-dots" aria-hidden="true">•••</span><div>{fixtureMode ? 'Готовим демонстрационный ответ' : 'Готовим ответ по документам'}<small>Можно отменить ожидание</small></div><button onClick={chat.cancel}>Отменить</button></div>}
            {turn.state === 'cancelled' && <div className="cancelled-state">Ожидание отменено. Вопрос сохранён.{index === chat.turns.length - 1 && <button className="text-action" onClick={() => chat.retry(turn.query.request_id)}>Повторить вопрос</button>}</div>}
            {turn.answer && <AnswerCard answer={turn.answer} isCurrent={index === chat.turns.length - 1}
              sourceContext={sourceContext(turn.query, turn.answer)}
              retry={() => chat.retry(turn.query.request_id)} continueChat={() => input.current?.focus()}
              openSource={(reference, trigger) => setSource({ reference, trigger, query: turn.query, answer: turn.answer! })} />}
          </section>)}
        </div>
      </main>
      <footer className="composer-area"><form className="composer" onSubmit={event => { event.preventDefault(); submit() }}>
        <label className="sr-only" htmlFor="question">Ваш юридический вопрос</label>
        <textarea ref={input} id="question" rows={2} maxLength={12000} placeholder={next?.placeholder ?? 'Задайте юридический вопрос…'} value={draft}
          onChange={event => setDraft(event.target.value)} onKeyDown={event => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
              event.preventDefault(); submit()
            }
          }} />
        <div className="composer-bottom">
          <button className="send-button" type="submit" disabled={!draft.trim() || chat.pending} aria-label="Отправить вопрос"><span aria-hidden="true">↑</span></button></div>
      </form></footer>
    </div>
    {source && <DocumentViewer source={source.reference} documents={catalog.documents}
      passages={catalog.passages} state={sourceContext(source.query, source.answer)} close={closeSource} />}
  </div>
}
