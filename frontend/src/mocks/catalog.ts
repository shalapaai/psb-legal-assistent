import data from './scenarios.json'
import type { Answer, Document, Passage, Query } from '../shared/contracts'

export interface Scenario {
  name: string
  query: Query
  answer: Answer
  ui: {
    status_label: string
    next_action: { type: string; label: string }
    selected_passage_id: string | null
    notice: string
    preserve_question: boolean
  }
}

interface Catalog {
  schema_version: string
  mock: boolean
  documents: Document[]
  passages: Passage[]
  cases: Scenario[]
}

export const catalog = data as Catalog
export const scenarios = catalog.cases
export const scenarioNames: Record<string, string> = {
  lease_answered: 'Аренда: сумма и срок',
  answered: 'Подтверждённый ответ',
  partial: 'Частичный ответ',
  clarification: 'Нужно уточнение',
  insufficient_evidence: 'Недостаточно документов',
  refused_illegal: 'Правомерная помощь',
  out_of_scope: 'Вне юридической роли',
  technical_error: 'Техническая ошибка',
}
