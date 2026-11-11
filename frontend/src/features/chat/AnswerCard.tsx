import { useId, useState } from 'react'
import type { Answer } from '../../shared/contracts'
import { catalog, scenarios } from '../../mocks/catalog'

export function AnswerCard({ answer, retry, continueChat }: {
  answer: Answer; retry: () => void; continueChat: () => void
}) {
  const [expanded, setExpanded] = useState<string | null>(null)
  const id = useId()
  const meta = scenarios.find(item => item.answer.status === answer.status)!.ui
  const gap = answer.status === 'clarification' ? 'Нужно уточнить' : 'Что пока не установлено'

  function reveal(passageId: string) {
    setExpanded(passageId)
    requestAnimationFrame(() => document.getElementById(`${id}-${passageId}`)?.scrollIntoView({ block: 'nearest' }))
  }

  return <article className={`answer-card answer-${answer.status}`} aria-label="Ответ ассистента">
    <div className="answer-heading"><span className="assistant-avatar" aria-hidden="true">П</span>
      <span>Юридический ассистент</span><span className="answer-state">{meta.status_label}</span></div>
    {answer.status === 'technical_error' && <h2>Не удалось получить ответ</h2>}
    {answer.reason && <p>{answer.reason}</p>}
    {answer.status === 'insufficient_evidence' && <p>В переданных документах не хватает оснований для полного ответа.</p>}
    {answer.claims.map((claim, index) => <p className="claim" key={index}>{claim.text}{' '}
      {claim.passage_ids.map(pid => {
        const number = answer.sources.findIndex(source => source.passage_id === pid) + 1
        return <button className="citation" key={pid} onClick={() => reveal(pid)}
          aria-label={`Показать основание ${number}`}>{number}</button>
      })}</p>)}
    {answer.missing_information.length > 0 && <div className="gap"><h3>{gap}</h3>
      <ul>{answer.missing_information.map(item => <li key={item}>{item}</li>)}</ul></div>}
    {answer.clarification_question && <p className="clarification-question">{answer.clarification_question}</p>}
    {answer.sources.length > 0 && <section className="sources" aria-label="Основания ответа">
      <h3>Основания <span>{answer.sources.length}</span></h3>
      {answer.sources.map((source, index) => {
        const doc = catalog.documents.find(item => item.document_id === source.document_id)
        const passage = catalog.passages.find(item => item.passage_id === source.passage_id)
        if (!doc || !passage) return <p role="alert" key={source.passage_id}>Источник недоступен.</p>
        const open = expanded === source.passage_id
        return <div className="source-card" id={`${id}-${source.passage_id}`} key={source.passage_id}>
          <button className="source-toggle" aria-expanded={open} aria-controls={`${id}-quote-${index}`}
            onClick={() => setExpanded(open ? null : source.passage_id)}>
            <span className="source-number">{index + 1}</span>
            <span className="source-title">{doc.title}<small>{passage.locator ?? 'Фрагмент документа'} · {doc.version_label ? `Редакция ${doc.version_label}` : 'Редакция не обозначена'}</small></span>
            <span className="source-chevron" aria-hidden="true">{open ? '−' : '+'}</span>
          </button>
          {open && <blockquote id={`${id}-quote-${index}`}>{source.quote}</blockquote>}
        </div>
      })}
    </section>}
    {answer.status === 'technical_error'
      ? <button className="action-button" onClick={retry}>Повторить вопрос <span aria-hidden="true">↻</span></button>
      : !['answered'].includes(answer.status) && <button className="text-action" onClick={continueChat}>{meta.next_action.label} <span aria-hidden="true">→</span></button>}
  </article>
}
