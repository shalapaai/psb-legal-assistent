import type { Query } from '../contracts'
import { invalid, record, strings, text } from './validation'
import { isoDate } from './source-contract'

export type PeriodState = 'snapshot_does_not_establish_validity' | 'date_is_not_the_event'
  | 'not_yet_effective' | 'no_longer_effective' | 'period_crosses_change'
  | 'before_available_edition' | 'period_crosses_available_edition'
  | 'candidate_subject_to_conditions' | 'validity_not_established'
export interface EventPeriod {
  first_day: string; last_day: string
  precision: 'day' | 'month' | 'year' | 'year_range'
  role: 'event' | 'specification' | 'delivery' | 'issue' | 'reference' | 'negated_date'
  source: 'question' | 'event_date' | 'history.user'
  relation: 'within' | 'after' | 'before' | 'on_or_after' | 'on_or_before'
}
export interface SpecificationCondition {
  field: 'specification_signed_at'; operator: 'gt' | 'ge'; boundary: string
  state: 'evaluated' | 'requires_specification_date'
  period_states: { period_index: number; state: 'met' | 'not_met' | 'needs_precise_date' }[]
}
export interface SourceContext {
  request_id: string
  periods: EventPeriod[]
  date_uncertainties: string[]
  document_states: { document_id: string; period_states: PeriodState[]
    specification_condition: SpecificationCondition | null }[]
  preferred_company_editions: { period_index: number; document_id: string }[]
}

function choice<T extends string>(value: unknown, values: readonly T[]): T {
  if (typeof value !== 'string' || !values.includes(value as T)) return invalid()
  return value as T
}
function array(value: unknown): unknown[] { return Array.isArray(value) ? value : invalid() }
function day(value: unknown): string { return isoDate(value) ?? invalid() }
function index(value: unknown, size: number): number {
  return Number.isSafeInteger(value) && Number(value) >= 0 && Number(value) < size ? Number(value) : invalid()
}
const periodStates: PeriodState[] = ['snapshot_does_not_establish_validity', 'date_is_not_the_event',
  'not_yet_effective', 'no_longer_effective', 'period_crosses_change', 'before_available_edition',
  'period_crosses_available_edition', 'candidate_subject_to_conditions', 'validity_not_established']

/** Strict web-only projection of legal_timeline; Query/Answer v0.2 stays unchanged. */
export function parseSourceContext(value: unknown, requestId: string, documentIds: string[]): SourceContext {
  const data = record(value, ['request_id', 'periods', 'date_uncertainties', 'document_states', 'preferred_company_editions'])
  if (text(data.request_id) !== requestId) return invalid()
  const periods = array(data.periods).map(value => {
    const p = record(value, ['first_day', 'last_day', 'precision', 'role', 'source', 'relation'])
    const first = day(p.first_day), last = day(p.last_day)
    if (last < first) return invalid()
    return { first_day: first, last_day: last,
      precision: choice(p.precision, ['day', 'month', 'year', 'year_range'] as const),
      role: choice(p.role, ['event', 'specification', 'delivery', 'issue', 'reference', 'negated_date'] as const),
      source: choice(p.source, ['question', 'event_date', 'history.user'] as const),
      relation: choice(p.relation, ['within', 'after', 'before', 'on_or_after', 'on_or_before'] as const) }
  })
  const documentStates = array(data.document_states).map(value => {
    const d = record(value, ['document_id', 'period_states', 'specification_condition'])
    const states = array(d.period_states).map(value => choice(value, periodStates))
    if (states.length !== periods.length) return invalid()
    let condition: SpecificationCondition | null = null
    if (d.specification_condition !== null) {
      const c = record(d.specification_condition, ['field', 'operator', 'boundary', 'state', 'period_states'])
      const checks = array(c.period_states).map(value => {
        const check = record(value, ['period_index', 'state'])
        const i = index(check.period_index, periods.length)
        if (periods[i].role !== 'specification') return invalid()
        return { period_index: i, state: choice(check.state, ['met', 'not_met', 'needs_precise_date'] as const) }
      })
      const state = choice(c.state, ['evaluated', 'requires_specification_date'] as const)
      const specificationCount = periods.filter(p => p.role === 'specification').length
      if ((state === 'evaluated') !== (checks.length > 0)
        || checks.length !== specificationCount
        || new Set(checks.map(c => c.period_index)).size !== checks.length) return invalid()
      condition = { field: choice(c.field, ['specification_signed_at'] as const),
        operator: choice(c.operator, ['gt', 'ge'] as const), boundary: day(c.boundary), state, period_states: checks }
    }
    return { document_id: text(d.document_id), period_states: states, specification_condition: condition }
  })
  const ids = documentStates.map(d => d.document_id)
  if (ids.length !== documentIds.length || new Set(ids).size !== ids.length
    || ids.some(id => !documentIds.includes(id))) return invalid()
  const preferred = array(data.preferred_company_editions).map(value => {
    const p = record(value, ['period_index', 'document_id'])
    const id = text(p.document_id), i = index(p.period_index, periods.length)
    if (!documentIds.includes(id)
      || documentStates.find(d => d.document_id === id)?.period_states[i] !== 'candidate_subject_to_conditions') return invalid()
    return { period_index: i, document_id: id }
  })
  return { request_id: requestId, periods, date_uncertainties: strings(data.date_uncertainties),
    document_states: documentStates, preferred_company_editions: preferred }
}

export async function loadSourceContext(query: Query, documentIds: string[], signal: AbortSignal): Promise<SourceContext> {
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
  const response = await fetch('/api/source-context', { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, signal,
    body: JSON.stringify({ ...query, document_ids: documentIds }) })
  if (!response.ok) throw new Error('Пояснение применимости недоступно.')
  const data: unknown = await response.json()
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
  return parseSourceContext(data, query.request_id, documentIds)
}
