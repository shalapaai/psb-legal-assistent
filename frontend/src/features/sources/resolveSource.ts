import type { Answer, Document, Passage } from '../../shared/contracts'

export type SourceReference = Answer['sources'][number]
export type ResolvedSource = {
  status: 'ready'
  document: Document
  passage: Passage
  before: string
  selected: string
  after: string
} | { status: 'unavailable'; message: string }

export function resolveSource(
  source: SourceReference, documents: Document[], passages: Passage[],
): ResolvedSource {
  const document = documents.find(item => item.document_id === source.document_id)
  const passage = passages.find(item => item.passage_id === source.passage_id)
  if (!document || !passage || passage.document_id !== document.document_id) {
    return { status: 'unavailable', message: 'Документ или подтверждающий фрагмент не найден. Вернитесь к ответу и выберите другое основание.' }
  }
  if (typeof document.text !== 'string' || typeof passage.text !== 'string' || typeof source.quote !== 'string') {
    return { status: 'unavailable', message: 'Источник имеет некорректный формат.' }
  }
  const characters = Array.from(document.text)
  const { start, end } = passage
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end <= start || end > characters.length
    || characters.slice(start, end).join('') !== passage.text
    || !source.quote || !passage.text.includes(source.quote)) {
    return { status: 'unavailable', message: 'Не удалось сопоставить основание с исходным текстом. Фрагмент не будет выделен. Вернитесь к ответу и выберите другое основание.' }
  }
  // Anchor inside the verified passage, never at a same-looking quote elsewhere.
  // The first occurrence within this passage is deterministic if a quote repeats.
  const prefix = passage.text.slice(0, passage.text.indexOf(source.quote))
  const quoteStart = start + Array.from(prefix).length
  const quoteEnd = quoteStart + Array.from(source.quote).length
  return { status: 'ready', document, passage, before: characters.slice(0, quoteStart).join(''),
    selected: source.quote, after: characters.slice(quoteEnd).join('') }
}
