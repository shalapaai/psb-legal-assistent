import type { Document } from '../../shared/contracts'
import type { EventPeriod, PeriodState } from '../../shared/api/source-context'
import type { ContextState } from './useSourceContext'
import './source-applicability.css'

export function formatSourceDate(value: string | null): string {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000-')) return 'Не установлена'
  const parsed = new Date(`${value}T00:00:00Z`)
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value
    ? new Intl.DateTimeFormat('ru-RU', { timeZone: 'UTC' }).format(parsed) : 'Не установлена'
}

const comparisons: Record<PeriodState, string> = {
  candidate_subject_to_conditions: 'Совпадает по известному периоду; остальные условия нужно проверить.',
  snapshot_does_not_establish_validity: 'Дата выгрузки не устанавливает действие нормы на эту дату.',
  date_is_not_the_event: 'Эта дата не принята за дату события.',
  not_yet_effective: 'До указанного начала действия документа.',
  no_longer_effective: 'После указанного окончания действия редакции.',
  period_crosses_change: 'Период захватывает изменение действия; нужна более точная дата.',
  before_available_edition: 'Раньше имеющейся редакции; нужная редакция не установлена.',
  period_crosses_available_edition: 'Период пересекает дату имеющейся редакции; нужна более точная дата.',
  validity_not_established: 'Известных метаданных недостаточно для определения действия на эту дату.',
}
const roles: Record<EventPeriod['role'], string> = {
  event: 'Событие', specification: 'Подписание спецификации', delivery: 'Поставка',
  issue: 'Выпуск', reference: 'Дата упомянутого документа', negated_date: 'Отрицаемая дата',
}
function periodLabel(period: EventPeriod): string {
  const first = formatSourceDate(period.first_day), last = formatSourceDate(period.last_day)
  const relation = { within: '', after: 'после ', before: 'раньше ', on_or_after: 'начиная с ', on_or_before: 'до или на ' }[period.relation]
  return `${roles[period.role]}: ${relation}${first}${first === last ? '' : ' — ' + last}${period.source === 'history.user' ? ' (из истории диалога)' : ''}`
}

export function sourceApplicabilitySummary(document: Document, state: ContextState) {
  if (document.kind === 'law') return {
    title: 'Текст закона из базы',
    hint: 'Дата выгрузки фиксирует получение текста, а не начало действия закона. Действие нормы на дату события и редакционные изменения проверяются по тексту.',
    warning: false,
  }
  if (state.status === 'demonstration') return { title: 'Применимость в примере не проверяется',
    hint: 'Показаны метаданные подготовленного примера. Они не подтверждают действие документа на дату вашего вопроса.', warning: false }
  if (state.status === 'loading') return { title: 'Пояснение даты загружается',
    hint: 'Даты и условия документа доступны ниже. Применимость к событию пока не установлена.', warning: false }
  if (state.status !== 'ready') return { title: 'Пояснение применимости недоступно',
    hint: 'Исходный текст и известные даты сохранены. По ним нельзя автоматически подтвердить применимость к вопросу.', warning: true }
  const context = state.context
  const documentState = context.document_states.find(d => d.document_id === document.document_id)
  if (context.date_uncertainties.length) return { title: 'Нужно уточнить дату',
    hint: 'В вопросе или истории есть некорректная дата. Уточните её перед выбором редакции.', warning: true }
  const condition = documentState?.specification_condition
  if (condition?.state === 'requires_specification_date') return { title: 'Нужна дата подписания спецификации',
    hint: 'Дата поставки и дата подписания допсоглашения не заменяют дату спецификации. Условие применения приведено ниже.', warning: true }
  if (condition?.period_states.some(p => p.state !== 'met')) return { title: 'Проверьте условие по дате спецификации',
    hint: 'Указанные даты не подтверждают выполнение условия для всех партий. Сравнение и исходная формулировка приведены ниже.', warning: true }
  const relevant = (documentState?.period_states ?? []).filter((_, i) =>
    !['reference', 'issue', 'negated_date'].includes(context.periods[i].role))
  if (!relevant.length) return { title: 'Дата события не установлена',
    hint: 'Без даты события нельзя определить редакцию для ответа. Дата подписания или выгрузки документа её не заменяет.', warning: false }
  const states = [...new Set(relevant)]
  if (states.length > 1) return { title: 'Разные периоды требуют проверки',
    hint: 'Сравнение приведено отдельно для каждой даты. Единую применимость документа ко всем датам подтвердить нельзя.', warning: true }
  const comparison = states[0]
  if (comparison === 'candidate_subject_to_conditions') return {
    title: document.valid_to ? 'Историческая основа ответа' : 'Совпадает по известному периоду',
    hint: document.valid_to
      ? 'В ответе приведена редакция для прошлого события, с указанным окончанием действия. Совпадение периода не подтверждает все условия применения.'
      : 'Указанная дата соответствует известным временным границам. Остальные условия применения нужно проверить по источнику.',
    warning: false,
  }
  return { title: comparison === 'validity_not_established' ? 'Действие на дату не установлено' : 'Есть временное ограничение',
    hint: comparisons[comparison], warning: comparison !== 'validity_not_established' }
}

export function applicabilityMatters(document: Document, state: ContextState): boolean {
  if (document.valid_to) return true
  if (document.kind === 'law') return state.status === 'ready'
    && state.context.periods.some(p => ['event', 'specification', 'delivery'].includes(p.role))
  const note = sourceApplicabilitySummary(document, state)
  return note.warning || (state.status === 'ready' && note.title !== 'Дата события не установлена')
}

export function SourceDates({ document, compact = false }: { document: Document; compact?: boolean }) {
  const rows: [string, string | null][] = [
    ['Редакция', document.version_label ?? (compact ? null : 'Редакция не обозначена')],
    ['Дата подписания', document.signed_at ? formatSourceDate(document.signed_at) : compact ? null : 'Не установлена'],
    ['Начало действия', document.valid_from ? formatSourceDate(document.valid_from) : compact ? null : 'Не установлена'],
    ['Окончание действия', document.valid_to ? formatSourceDate(document.valid_to) + ' (не включая дату)' : compact ? null : 'Не установлена'],
    ['Дата выгрузки', document.snapshot_date ? formatSourceDate(document.snapshot_date) : compact ? null : 'Не установлена'],
  ]
  return <dl className={compact ? 'source-dates' : 'document-metadata'}>
    {rows.filter(([, value]) => value !== null).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
  </dl>
}

function PeriodDetails({ document, state }: { document: Document; state: ContextState }) {
  if (state.status !== 'ready') return null
  const assessment = state.context.document_states.find(d => d.document_id === document.document_id)
  if (!assessment) return null
  const condition = assessment.specification_condition
  return <>
    {!!state.context.periods.length && <ul className="source-periods">{state.context.periods.map((p, i) =>
      <li key={i}><span>{periodLabel(p)}</span><small>{comparisons[assessment.period_states[i]]}</small></li>)}</ul>}
    {condition && <div className="source-condition">
      <p>Условие по спецификации: {condition.operator === 'gt' ? 'после' : 'начиная с'} {formatSourceDate(condition.boundary)}.</p>
      {condition.state === 'requires_specification_date' ? <p>Дата подписания спецификации не указана.</p>
        : <ul>{condition.period_states.map(check => <li key={check.period_index}>
          {periodLabel(state.context.periods[check.period_index])}: {{ met: 'условие по дате выполнено', not_met: 'условие по дате не выполнено', needs_precise_date: 'нужна более точная дата' }[check.state]}.
        </li>)}</ul>}
    </div>}
  </>
}

export function SourceApplicability({ document, state, compact = false }: {
  document: Document; state: ContextState; compact?: boolean
}) {
  const note = sourceApplicabilitySummary(document, state)
  return <div className={`source-applicability ${note.warning ? 'source-applicability-warning' : ''}`} role="note" aria-label="Дата и применимость источника">
    <h3>{note.title}</h3><p>{note.hint}</p>
    {compact ? <details><summary>Даты и условия применения</summary>
      <SourceDates document={document} compact />
      {document.applicability && <blockquote className="source-conditions-quote">{document.applicability}</blockquote>}
      <PeriodDetails document={document} state={state} />
    </details> : <PeriodDetails document={document} state={state} />}
  </div>
}
