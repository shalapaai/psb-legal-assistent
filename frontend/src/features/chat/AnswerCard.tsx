import { useId, useState } from 'react'
import type { Answer } from '../../shared/contracts'
import { followUp, statusLabels } from './follow-up'
import { SourceCard } from '../sources/SourceCard'
import type { SourceReference } from '../sources/resolveSource'
import type { ContextState } from '../sources/useSourceContext'
import { sourceCatalog } from '../../shared/api/sources'
import { answerForCopy, canCopy, copyText } from './copy-answer'

const continueLabels: Partial<Record<Answer['status'], string>> = {
  insufficient_evidence: 'Уточнить вопрос',
  refused_illegal: 'Задать правомерный вопрос',
  out_of_scope: 'Задать юридический вопрос',
}

export function AnswerCard({ answer, sourceContext, isCurrent, retry, continueChat, openSource }: {
  answer: Answer; retry: () => void; continueChat: () => void
  sourceContext: ContextState
  isCurrent: boolean
  openSource: (source: SourceReference, trigger: HTMLElement) => void
}) {
  const [expanded, setExpanded] = useState<string | null>(null)
  const [copied, setCopied] = useState<'idle' | 'done' | 'failed'>('idle')
  const id = useId()
  const next = followUp(answer)
  const continueLabel = continueLabels[answer.status]
  const gap = answer.status === 'clarification' ? 'Нужно уточнить' : 'Что пока не установлено'

  return <article className={`answer-card answer-${answer.status}`} aria-label="Ответ ассистента">
    <div className="answer-heading"><span className="assistant-avatar" aria-hidden="true">П</span>
      <span>Юридический ассистент</span><span className="answer-state">{statusLabels[answer.status]}</span></div>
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
      {answer.sources.map((source, index) => <SourceCard key={source.passage_id} state={sourceContext}
        source={source} number={index + 1} id={`${id}-${source.passage_id}`}
        expanded={expanded === source.passage_id}
        toggle={() => setExpanded(expanded === source.passage_id ? null : source.passage_id)}
        open={openSource} />)}
    </section>}
    {canCopy(answer) && <div className="copy-answer">
      <button type="button" className="text-action" onClick={async () => {
        const catalog = sourceCatalog()
        setCopied(await copyText(answerForCopy(answer, catalog.documents, catalog.passages)) ? 'done' : 'failed')
      }}>Копировать ответ с основаниями</button>
      <span className="copy-status" role="status" aria-live="polite">{copied === 'done'
        ? 'Скопировано: текст ответа и основания' : copied === 'failed'
          ? 'Не удалось скопировать — выделите текст ответа вручную' : ''}</span>
    </div>}
    {isCurrent && answer.status === 'technical_error' &&
      <button className="action-button" onClick={retry}>Повторить вопрос <span aria-hidden="true">↻</span></button>}
    {isCurrent && next && <section className="follow-up" aria-labelledby={`${id}-next`}>
      <h3 id={`${id}-next`}>{next.title}</h3>
      <p>{next.hint}</p>
      <button className="text-action" onClick={continueChat}>{next.label} <span aria-hidden="true">→</span></button>
    </section>}
    {isCurrent && continueLabel && <button className="text-action" onClick={continueChat}>{continueLabel} <span aria-hidden="true">→</span></button>}
  </article>
}
