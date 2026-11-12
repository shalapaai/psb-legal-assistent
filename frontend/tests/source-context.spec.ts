import { expect, test } from '@playwright/test'
import type { Query } from '../src/shared/contracts'
import { loadSourceContext, parseSourceContext, type SourceContext } from '../src/shared/api/source-context'

const query: Query = { request_id: 'context-1', question: 'Согласование 01.08.2024?',
  history: [{ role: 'user', content: 'Проверяем договор.' }], event_date: null, document_ids: [] }
const sample: SourceContext = {
  request_id: query.request_id,
  periods: [{ first_day: '2024-08-01', last_day: '2024-08-01', precision: 'day',
    role: 'event', source: 'question', relation: 'within' }],
  date_uncertainties: [],
  document_states: [{ document_id: 'doc-1', period_states: ['candidate_subject_to_conditions'], specification_condition: null }],
  preferred_company_editions: [{ period_index: 0, document_id: 'doc-1' }],
}

test('temporal projection keeps exact dates, roles and per-document states', () => {
  expect(parseSourceContext(sample, query.request_id, ['doc-1'])).toEqual(sample)
  const missing = { ...sample, periods: [], document_states: [{ ...sample.document_states[0], period_states: [] }], preferred_company_editions: [] }
  expect(parseSourceContext(missing, query.request_id, ['doc-1']).periods).toEqual([])
})

test('foreign answers/documents, impossible dates and invented approval states are rejected', () => {
  for (const value of [null, { ...sample, request_id: 'different-answer' }, { ...sample, extra: true },
    { ...sample, document_states: [] }, { ...sample, document_states: [sample.document_states[0], sample.document_states[0]] },
    { ...sample, document_states: [{ ...sample.document_states[0], document_id: 'foreign' }] },
    { ...sample, document_states: [{ ...sample.document_states[0], period_states: ['verified'] }] },
    { ...sample, periods: [{ ...sample.periods[0], first_day: '2025-02-31' }] },
    { ...sample, periods: [{ ...sample.periods[0], last_day: '2023-01-01' }] },
    { ...sample, periods: [{ ...sample.periods[0], source: 'assistant' }] },
    { ...sample, preferred_company_editions: [{ period_index: 4, document_id: 'doc-1' }] },
  ]) expect(() => parseSourceContext(value, query.request_id, ['doc-1'])).toThrow()
})

test('specification checks must cover exactly the specification dates', () => {
  const value: SourceContext = { ...structuredClone(sample), preferred_company_editions: [] }
  value.periods[0].role = 'specification'
  value.document_states[0].specification_condition = { field: 'specification_signed_at', operator: 'gt', boundary: '2024-10-01',
    state: 'evaluated', period_states: [{ period_index: 0, state: 'not_met' }] }
  expect(parseSourceContext(value, query.request_id, ['doc-1'])).toEqual(value)
  for (const checks of [[], [{ period_index: 1, state: 'met' }],
    [{ period_index: 0, state: 'approved' }], [{ period_index: 0, state: 'met' }, { period_index: 0, state: 'met' }]]) {
    const broken = structuredClone(value)
    Object.assign(broken.document_states[0].specification_condition!, { period_states: checks })
    expect(() => parseSourceContext(broken, query.request_id, ['doc-1'])).toThrow()
  }
})

test('context request preserves original question/history and restricts documents to the answer', async () => {
  const original = globalThis.fetch
  try {
    globalThis.fetch = async (url, init) => {
      expect(url).toBe('/api/source-context')
      expect(init?.method).toBe('POST')
      expect(JSON.parse(String(init?.body))).toEqual({ ...query, document_ids: ['doc-1'] })
      return new Response(JSON.stringify(sample))
    }
    expect(await loadSourceContext(query, ['doc-1'], new AbortController().signal)).toEqual(sample)
  } finally { globalThis.fetch = original }
})

test('cancellation and an HTTP failure cannot be mistaken for a completed assessment', async () => {
  const original = globalThis.fetch, controller = new AbortController()
  let release!: () => void
  const held = new Promise<void>(resolve => { release = resolve })
  try {
    globalThis.fetch = async () => { await held; return new Response(JSON.stringify(sample)) }
    const pending = loadSourceContext(query, ['doc-1'], controller.signal)
    controller.abort(); release()
    await expect(pending).rejects.toHaveProperty('name', 'AbortError')
    globalThis.fetch = async () => new Response('PRIVATE_UPSTREAM_ERROR', { status: 503 })
    await expect(loadSourceContext(query, ['doc-1'], new AbortController().signal)).rejects.toThrow('Пояснение применимости недоступно.')
  } finally { globalThis.fetch = original }
})
