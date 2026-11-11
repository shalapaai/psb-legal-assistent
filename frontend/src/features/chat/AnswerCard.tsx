import { useId, useState } from 'react'
import type { Answer } from '../../shared/contracts'
import { scenarios } from '../../mocks/catalog'
import { SourceCard } from '../sources/SourceCard'
import type { SourceReference } from '../sources/resolveSource'

export function AnswerCard({ answer, retry, continueChat, openSource }: {
  answer: Answer; retry: () => void; continueChat: () => void
  openSource: (source: SourceReference, trigger: HTMLElement) => void
}) {
  const [expanded, setExpanded] = useState<string | null>(null)
  const id = useId()
  const meta = scenarios.find(item => item.answer.status === answer.status)!.ui
  const gap = answer.status === 'clarification' ? 'Нужно уточнить' : 'Что пока не установлено'

  return <article className={`answer-card answer-${answer.status}`} aria-label="Ответ ассистента">
    <div className="answer-heading"><span className="assistant-avatar" aria-hidden="true">П</span>
      <span>Юридический ассистент</span><span className="answer-state">{meta.status_label}</span></div>
    {answer.status === 'technical_error' && <h2>Не удалось получить ответ</h2>}
    {answer.reason && <p>{answer.reason}</p>}
    {answer.status === 'insufficient_evidence' && <p>В переданных документах не хватает оснований для полного ответа.</p>}
    {answer.claims.map((claim, index) => <p className="claim" key={index}>{claim.text}{' '}
      {claim.passage_ids.map(pid => {
        const number = answer.sources.findIndex(source => source.passage_id === pid) + 1
        return <button className="citation" key={pid} onClick={event => {
          setExpanded(pid)
          const source = answer.sources.find(item => item.passage_id === pid)
          if (source) openSource(source, event.currentTarget)
        }}
          aria-label={`Показать основание ${number}`}>{number}</button>
      })}</p>)}
    {answer.missing_information.length > 0 && <div className="gap"><h3>{gap}</h3>
      <ul>{answer.missing_information.map(item => <li key={item}>{item}</li>)}</ul></div>}
    {answer.clarification_question && <p className="clarification-question">{answer.clarification_question}</p>}
    {answer.sources.length > 0 && <section className="sources" aria-label="Основания ответа">
      <h3>Основания <span>{answer.sources.length}</span></h3>
      {answer.sources.map((source, index) => <SourceCard key={source.passage_id}
        source={source} number={index + 1} id={`${id}-${source.passage_id}`}
        expanded={expanded === source.passage_id}
        toggle={() => setExpanded(expanded === source.passage_id ? null : source.passage_id)}
        open={openSource} />)}
    </section>}
    {answer.status === 'technical_error'
      ? <button className="action-button" onClick={retry}>Повторить вопрос <span aria-hidden="true">↻</span></button>
      : !['answered'].includes(answer.status) && <button className="text-action" onClick={continueChat}>{meta.next_action.label} <span aria-hidden="true">→</span></button>}
  </article>
}
