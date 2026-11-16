import type { Document } from '../contracts'
import { invalid, optionalText, record, text } from './validation'
import { isoDate, parseDocument } from './source-contract'

export type DocumentSummary = Omit<Document, 'text'>

function parseSummary(value: unknown): DocumentSummary {
  const data = record(value, ['document_id', 'title', 'source_name', 'kind',
    'version_label', 'valid_from', 'valid_to', 'signed_at', 'snapshot_date', 'applicability'])
  if (!['company', 'law'].includes(data.kind as string)) return invalid()
  return { document_id: text(data.document_id), title: text(data.title), source_name: text(data.source_name),
    kind: data.kind as Document['kind'], version_label: optionalText(data.version_label),
    valid_from: isoDate(data.valid_from), valid_to: isoDate(data.valid_to), signed_at: isoDate(data.signed_at),
    snapshot_date: isoDate(data.snapshot_date), applicability: optionalText(data.applicability) }
}

async function getJson(path: string, signal: AbortSignal): Promise<unknown> {
  const response = await fetch(path, { signal })
  if (!response.ok) throw new Error('Документ недоступен.')
  return response.json()
}

export async function loadDocumentList(signal: AbortSignal): Promise<DocumentSummary[]> {
  const payload = await getJson('/api/documents', signal)
  if (!Array.isArray(payload)) return invalid()
  return payload.map(parseSummary)
}

export async function loadDocument(id: string, signal: AbortSignal): Promise<Document> {
  return parseDocument(await getJson(`/api/documents/${encodeURIComponent(id)}`, signal), id)
}
