import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'
import type { Answer, Document, Passage } from '../src/shared/contracts'
import { parseDocument, parsePassage } from '../src/shared/api/source-contract'
import { SourceRepository } from '../src/shared/api/source-repository'
import { resolveSource } from '../src/features/sources/resolveSource'

const data = JSON.parse(readFileSync(new URL('../src/mocks/scenarios.json', import.meta.url), 'utf8'))
const doc = data.documents.find((d: Document) => d.document_id === 'lease-a08-2024') as Document
const passages = data.passages.filter((p: Passage) => p.document_id === doc.document_id) as Passage[]
const answer = data.cases.find((c: { name: string }) => c.name === 'lease_answered').answer as Answer
const payload = (url: string) => url.includes('/documents/') ? structuredClone(doc)
  : structuredClone(passages.find(p => url.endsWith(encodeURIComponent(p.passage_id))))
const fetcher = (change?: (value: unknown, url: string) => unknown) => async (input: RequestInfo | URL) => {
  const url = String(input), value = payload(url)
  return new Response(JSON.stringify(change ? change(value, url) : value))
}

test('Document and Passage v0.2 retain originals and unknown dates exactly', () => {
  expect(parseDocument(doc, doc.document_id)).toEqual(doc)
  expect(parsePassage(passages[0], passages[0].passage_id)).toEqual(passages[0])
  const value = { ...doc, version_label: null, valid_from: null, valid_to: null, signed_at: null, snapshot_date: null }
  expect(parseDocument(value, doc.document_id)).toEqual(value)
})

test('calendar dates, IDs, Unicode and field shapes are checked before rendering', () => {
  for (const value of [null, { ...doc, document_id: 'wrong' }, { ...doc, text: 1 },
    { ...doc, title: '\ud800' }, { ...doc, kind: 'unknown' }, { ...doc, signed_at: 'tomorrow' },
    { ...doc, valid_from: '2025-02-29' }, { ...doc, snapshot_date: '2024-13-01' },
    { ...doc, valid_to: '0000-01-01' }, { ...doc, valid_from: '2025-01-01', valid_to: '2025-01-01' },
    { ...doc, extra: 'ignored' }]) expect(() => parseDocument(value, doc.document_id)).toThrow()
  expect(parseDocument({ ...doc, signed_at: '2024-02-29' }, doc.document_id).signed_at).toBe('2024-02-29')
  for (const value of [{ ...passages[0], passage_id: 'wrong' }, { ...passages[0], end: -1 },
    { ...passages[0], start: 1.5 }, { ...passages[0], text: '' }]) {
    expect(() => parsePassage(value, passages[0].passage_id)).toThrow()
  }
})

test('multiple references to one document require just one document request', async () => {
  const calls: string[] = []
  const repository = new SourceRepository(async input => {
    calls.push(String(input)); return fetcher()(input)
  })
  await repository.load(answer, new AbortController().signal)
  expect(calls.filter(c => c.includes('/documents/'))).toHaveLength(1)
  expect(calls.filter(c => c.includes('/passages/'))).toHaveLength(answer.sources.length)
  expect(repository.snapshot().documents).toEqual([doc])
  for (const source of answer.sources) {
    expect(resolveSource(source, repository.snapshot().documents, repository.snapshot().passages).status).toBe('ready')
  }
})

for (const fault of ['wrong id', 'bad date', 'changed metadata', 'wrong document', 'bad offsets', 'forged quote', 'HTTP 404']) {
  test(`${fault} cannot replace a previously verified source snapshot`, async () => {
    let broken = false
    const repository = new SourceRepository(async input => {
      const url = String(input), value = payload(url) as Record<string, unknown>
      if (broken) {
        if (fault === 'HTTP 404') return new Response('{}', { status: 404 })
        if (url.includes('/documents/')) {
          if (fault === 'wrong id') value.document_id = 'not-requested'
          if (fault === 'bad date') value.valid_from = '2025-02-31'
          if (fault === 'changed metadata') value.valid_from = '2025-01-01'
        } else {
          if (fault === 'wrong document') value.document_id = 'different-file'
          if (fault === 'bad offsets') { value.start = Number(value.start) + 1; value.end = Number(value.end) + 1 }
          if (fault === 'forged quote') value.text = 'x'.repeat(Array.from(String(value.text)).length)
        }
      }
      return new Response(JSON.stringify(value))
    })
    await repository.load(answer, new AbortController().signal)
    const previous = repository.snapshot()
    broken = true
    await expect(repository.load(answer, new AbortController().signal)).rejects.toThrow()
    expect(repository.snapshot()).toBe(previous)
  })
}

test('aborted requests cannot publish sources even if fetch ignores abort', async () => {
  const controller = new AbortController()
  let release!: () => void
  const waiting = new Promise<void>(resolve => { release = resolve })
  const repository = new SourceRepository(async input => { await waiting; return fetcher()(input) })
  const loading = repository.load(answer, controller.signal)
  controller.abort(); release()
  await expect(loading).rejects.toHaveProperty('name', 'AbortError')
  expect(repository.snapshot()).toEqual({ documents: [], passages: [] })
})

test('a changed document under the same ID cannot corrupt older answers', async () => {
  let changed = false
  const repository = new SourceRepository(fetcher((value, url) => {
    if (changed && url.includes('/documents/')) (value as Document).text += '\nПодмена оригинала'
    return value
  }))
  await repository.load(answer, new AbortController().signal)
  const previous = repository.snapshot()
  changed = true
  await expect(repository.load(answer, new AbortController().signal)).rejects.toThrow()
  expect(repository.snapshot()).toBe(previous)
})

test('a short quotation is highlighted only inside the supplied passage', () => {
  const quote = 'Срок оплаты — 10 дней.'
  const prefix = `😀\r\n${quote}\r\n`
  const paragraph = `Условие. ${quote} Остальной контекст.`
  const document = { ...doc, text: prefix + paragraph + '\r\nКонец' }
  const start = Array.from(prefix).length
  const passage = { ...passages[0], text: paragraph, start, end: start + Array.from(paragraph).length }
  const source = { document_id: doc.document_id, passage_id: passage.passage_id, quote }
  const result = resolveSource(source, [document], [passage])
  expect(result.status).toBe('ready')
  if (result.status !== 'ready') return
  expect(result.before).toBe(prefix + 'Условие. ')
  expect(result.selected).toBe(quote)
  expect(result.before + result.selected + result.after).toBe(document.text)
})
