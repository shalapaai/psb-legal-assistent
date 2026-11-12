import type { Document, Passage } from '../contracts'
import { invalid, optionalText, record, text } from './validation'

export function isoDate(value: unknown): string | null {
  if (value === null) return null
  const iso = text(value)
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso) || iso.startsWith('0000-')) return invalid()
  const parsed = new Date(`${iso}T00:00:00Z`)
  if (!Number.isFinite(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== iso) return invalid()
  return iso
}

/** The same fields and exclusive valid_to boundary as Document v0.2. */
export function parseDocument(value: unknown, documentId: string): Document {
  const data = record(value, ['document_id', 'title', 'source_name', 'text', 'kind',
    'version_label', 'valid_from', 'valid_to', 'signed_at', 'snapshot_date', 'applicability'])
  if (text(data.document_id) !== documentId || !['company', 'law'].includes(data.kind as string)) return invalid()
  const from = isoDate(data.valid_from), to = isoDate(data.valid_to)
  if (from && to && to <= from) return invalid()
  return { document_id: documentId, title: text(data.title), source_name: text(data.source_name),
    text: text(data.text), kind: data.kind as Document['kind'], version_label: optionalText(data.version_label),
    valid_from: from, valid_to: to, signed_at: isoDate(data.signed_at),
    snapshot_date: isoDate(data.snapshot_date), applicability: optionalText(data.applicability) }
}

export function parsePassage(value: unknown, passageId: string): Passage {
  const data = record(value, ['passage_id', 'document_id', 'text', 'start', 'end', 'locator'])
  if (text(data.passage_id) !== passageId || !Number.isSafeInteger(data.start) || !Number.isSafeInteger(data.end)) return invalid()
  const start = data.start as number, end = data.end as number, content = text(data.text)
  if (start < 0 || end <= start || end - start !== Array.from(content).length) return invalid()
  return { passage_id: passageId, document_id: text(data.document_id), text: content,
    start, end, locator: optionalText(data.locator) }
}
