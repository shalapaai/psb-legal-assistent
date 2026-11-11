export type AnswerStatus = 'answered' | 'partial' | 'clarification' | 'insufficient_evidence'
  | 'refused_illegal' | 'out_of_scope' | 'technical_error'

export interface Query {
  request_id: string
  question: string
  history: { role: 'user' | 'assistant'; content: string }[]
  event_date: string | null
  document_ids: string[]
}

export interface Answer {
  request_id: string
  status: AnswerStatus
  answer_text: string
  claims: { text: string; passage_ids: string[] }[]
  sources: { passage_id: string; document_id: string; quote: string }[]
  missing_information: string[]
  clarification_question: string | null
  reason: string | null
}

export interface Document {
  document_id: string
  title: string
  source_name: string
  text: string
  kind: 'company' | 'law'
  version_label: string | null
  valid_from: string | null
  valid_to: string | null
  signed_at: string | null
  snapshot_date: string | null
  applicability: string | null
}

export interface Passage {
  passage_id: string
  document_id: string
  text: string
  start: number
  end: number
  locator: string | null
}
