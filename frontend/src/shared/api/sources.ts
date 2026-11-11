import type { Answer, Document, Passage } from '../contracts'
import { catalog } from '../../mocks/catalog'
import { resolveSource } from '../../features/sources/resolveSource'
import { fixtureMode } from './config'

const documents = new Map<string, Document>()
const passages = new Map<string, Passage>()
let live = { documents: [] as Document[], passages: [] as Passage[] }

export function sourceCatalog() {
  return fixtureMode ? catalog : live
}

export async function loadAnswerSources(answer: Answer, signal: AbortSignal) {
  const fetched = await Promise.all(answer.sources.map(async source => {
    const [documentResponse, passageResponse] = await Promise.all([
      fetch(`/api/documents/${encodeURIComponent(source.document_id)}`, { signal }),
      fetch(`/api/passages/${encodeURIComponent(source.passage_id)}`, { signal }),
    ])
    if (!documentResponse.ok || !passageResponse.ok) throw new Error('Source unavailable')
    const document = await documentResponse.json() as Document
    const passage = await passageResponse.json() as Passage
    if (resolveSource(source, [document], [passage]).status !== 'ready') throw new Error('Invalid source')
    return { document, passage }
  }))
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
  for (const { document, passage } of fetched) {
    documents.set(document.document_id, document)
    passages.set(passage.passage_id, passage)
  }
  live = { documents: [...documents.values()], passages: [...passages.values()] }
}
