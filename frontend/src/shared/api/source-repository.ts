import type { Answer, Document, Passage } from '../contracts'
import { resolveSource } from '../../features/sources/resolveSource'
import { parseDocument, parsePassage } from './source-contract'

export interface SourceCatalog { documents: Document[]; passages: Passage[] }

/** Validate a whole response before committing any source, including on cancellation. */
export class SourceRepository {
  private documents = new Map<string, Document>()
  private passages = new Map<string, Passage>()
  private view: SourceCatalog = { documents: [], passages: [] }
  constructor(private readonly fetcher: typeof fetch = (...args) => fetch(...args)) {}
  snapshot(): SourceCatalog { return this.view }

  async load(answer: Answer, signal: AbortSignal): Promise<void> {
    if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
    if (!answer.sources.length) return
    const controller = new AbortController()
    const abort = () => controller.abort()
    signal.addEventListener('abort', abort, { once: true })
    const get = async (path: string) => {
      const response = await this.fetcher(path, { signal: controller.signal })
      if (!response.ok) throw new Error('Источник недоступен.')
      try { return await response.json() as unknown }
      catch { throw new Error('Не удалось прочитать источник.') }
    }
    try {
      // One request per distinct ID per answer, even for many clauses of one file.
      const documentIds = [...new Set(answer.sources.map(s => s.document_id))]
      const passageIds = [...new Set(answer.sources.map(s => s.passage_id))]
      const [documents, passages] = await Promise.all([
        Promise.all(documentIds.map(async id => parseDocument(await get(`/api/documents/${encodeURIComponent(id)}`), id))),
        Promise.all(passageIds.map(async id => parsePassage(await get(`/api/passages/${encodeURIComponent(id)}`), id))),
      ])
      if (answer.sources.some(source => resolveSource(source, documents, passages).status !== 'ready')) {
        throw new Error('Основание не совпадает с исходным документом.')
      }
      for (const document of documents) {
        const old = this.documents.get(document.document_id)
        if (old && (old.text !== document.text || old.source_name !== document.source_name)) {
          throw new Error('Содержимое документа с тем же ID изменилось.')
        }
      }
      for (const passage of passages) {
        const old = this.passages.get(passage.passage_id)
        if (old && JSON.stringify(old) !== JSON.stringify(passage)) {
          throw new Error('Содержимое фрагмента с тем же ID изменилось.')
        }
      }
      if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
      documents.forEach(d => this.documents.set(d.document_id, Object.freeze(d)))
      passages.forEach(p => this.passages.set(p.passage_id, Object.freeze(p)))
      const view = { documents: [...this.documents.values()], passages: [...this.passages.values()] }
      Object.freeze(view.documents); Object.freeze(view.passages)
      this.view = Object.freeze(view)
    } catch (error) { controller.abort(); throw error }
    finally { signal.removeEventListener('abort', abort) }
  }
}
