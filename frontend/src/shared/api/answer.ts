import type { Answer, AnswerStatus } from '../contracts'
import { invalid, record, text, strings, optionalText } from './validation'

const statuses = new Set<AnswerStatus>(['answered', 'partial', 'clarification',
  'insufficient_evidence', 'refused_illegal', 'out_of_scope', 'technical_error'])


/** Mirror the shared v0.2 state invariants. Source contents are checked separately. */
export function parseAnswer(value: unknown, requestId: string): Answer {
  const data = record(value, ['request_id', 'status', 'answer_text', 'claims', 'sources',
    'missing_information', 'clarification_question', 'reason'])
  if (text(data.request_id) !== requestId || !statuses.has(data.status as AnswerStatus)) return invalid()
  const status = data.status as AnswerStatus
  const answerText = text(data.answer_text)
  if (Array.from(answerText).length > 10_000 || !Array.isArray(data.claims) || !Array.isArray(data.sources)) return invalid()
  const sources = data.sources.map(value => {
    const source = record(value, ['document_id', 'passage_id', 'quote'])
    return { document_id: text(source.document_id), passage_id: text(source.passage_id), quote: text(source.quote) }
  })
  const known = new Set(sources.map(source => source.passage_id))
  if (known.size !== sources.length) return invalid()
  const used = new Set<string>()
  const claims = data.claims.map(value => {
    const claim = record(value, ['text', 'passage_ids'])
    const ids = strings(claim.passage_ids)
    if (!ids.length || ids.some(id => !known.has(id))) return invalid()
    ids.forEach(id => used.add(id))
    return { text: text(claim.text), passage_ids: ids }
  })
  if (used.size !== known.size) return invalid()
  const gaps = strings(data.missing_information)
  const question = optionalText(data.clarification_question)
  const reason = optionalText(data.reason)
  const needsGaps = ['partial', 'clarification', 'insufficient_evidence'].includes(status)
  const needsReason = ['refused_illegal', 'out_of_scope', 'technical_error'].includes(status)
  if ((gaps.length > 0) !== needsGaps || (reason !== null) !== needsReason
    || (['answered', 'partial'].includes(status) && !claims.length)
    || (['clarification', 'insufficient_evidence', 'out_of_scope', 'technical_error'].includes(status) && claims.length)
    || (status === 'clarification' && question === null)
    || (question !== null && !['clarification', 'partial'].includes(status))) return invalid()
  return { request_id: requestId, status, answer_text: answerText, claims, sources,
    missing_information: gaps, clarification_question: question, reason }
}
