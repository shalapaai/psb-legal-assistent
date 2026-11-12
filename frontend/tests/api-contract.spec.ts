import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { parseAnswer } from '../src/shared/api/answer'
import { postQuestion, withRequestScope } from '../src/shared/api/http'
import type { Answer, Query } from '../src/shared/contracts'

const data = JSON.parse(readFileSync(new URL('../src/mocks/scenarios.json', import.meta.url), 'utf8'))
const query: Query = { request_id: 'contract-001', question: 'Когда платить?', history: [], event_date: null, document_ids: [] }
const base = () => ({ ...structuredClone(data.cases.find((c: { name: string }) => c.name === 'lease_answered').answer), request_id: query.request_id }) as Answer

for (const status of ['answered', 'partial', 'clarification', 'insufficient_evidence', 'refused_illegal', 'out_of_scope', 'technical_error']) {
  test(`v0.2 ${status} fixture is accepted without a server`, () => {
    const fixture = data.cases.find((c: { answer: Answer }) => c.answer.status === status)
    const value = { ...structuredClone(fixture.answer), request_id: query.request_id }
    expect(parseAnswer(value, query.request_id)).toEqual(value)
  })
}

test('broken states, forged references and model drafts are rejected', () => {
  const broken: unknown[] = [null, [], { status: 'answered', claims: [] },
    { ...base(), status: 'unknown' }, { ...base(), request_id: 'another' },
    { ...base(), answer_text: ' ' }, { ...base(), answer_text: 'я'.repeat(10001) },
    { ...base(), answer_text: '\ud800' }, { ...base(), draft: 'PRIVATE-DRAFT' },
    { ...base(), claims: [] }, { ...base(), claims: [null] },
    { ...base(), claims: [{ text: 'Текст', passage_ids: ['unknown'] }] },
    { ...base(), claims: [{ text: 'Текст', passage_ids: [] }] },
    { ...base(), sources: [base().sources[0], base().sources[0]] },
    { ...base(), missing_information: ['Пробел'] }, { ...base(), reason: 'Лишняя причина' },
    { ...base(), clarification_question: 'Лишний вопрос?' },
  ]
  for (const value of broken) expect(() => parseAnswer(value, query.request_id)).toThrow()
  const partial = { ...base(), status: 'partial', missing_information: [] }
  expect(() => parseAnswer(partial, query.request_id)).toThrow()
})

test('limits count Unicode code points rather than UTF-16 units', () => {
  expect(parseAnswer({ ...base(), answer_text: '📚'.repeat(10000) }, query.request_id).answer_text).toHaveLength(20000)
})

test('POST sends exactly Query and consumes the validated Answer', async () => {
  const original = globalThis.fetch
  try {
    globalThis.fetch = async (input, init) => {
      expect(input).toBe('/api/questions')
      expect(init?.method).toBe('POST')
      expect(init?.headers).toEqual({ 'Content-Type': 'application/json' })
      expect(JSON.parse(init!.body as string)).toEqual(query)
      return new Response(JSON.stringify(base()), { status: 200 })
    }
    expect(await postQuestion(query, new AbortController().signal)).toEqual(base())
  } finally { globalThis.fetch = original }
})

test('structured technical_error is preserved on HTTP 503', async () => {
  const original = globalThis.fetch
  const fixture = data.cases.find((c: { answer: Answer }) => c.answer.status === 'technical_error')
  const answer = { ...fixture.answer, request_id: query.request_id }
  try {
    globalThis.fetch = async () => new Response(JSON.stringify(answer), { status: 503 })
    expect(await postQuestion(query, new AbortController().signal)).toEqual(answer)
    globalThis.fetch = async () => new Response(JSON.stringify(base()), { status: 503 })
    await expect(postQuestion(query, new AbortController().signal)).rejects.toThrow()
  } finally { globalThis.fetch = original }
})

test('raw HTTP errors and damaged JSON never escape through diagnostics', async () => {
  const original = globalThis.fetch
  try {
    for (const value of ['PRIVATE_PROVIDER_BODY', JSON.stringify({ detail: 'PRIVATE_PROVIDER_BODY' })]) {
      globalThis.fetch = async () => new Response(value, { status: 401 })
      try { await postQuestion(query, new AbortController().signal); throw new Error('Expected rejection') }
      catch (error) { expect(String(error)).not.toContain('PRIVATE_PROVIDER_BODY') }
    }
  } finally { globalThis.fetch = original }
})

test('one deadline aborts a stalled request and permits another attempt', async () => {
  const outer = new AbortController()
  await expect(withRequestScope(outer.signal, 20, signal => new Promise((_, reject) => {
    signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true })
  }))).rejects.toHaveProperty('name', 'AbortError')
  expect(outer.signal.aborted).toBe(false)
  expect(await withRequestScope(outer.signal, 100, async () => 'next request')).toBe('next request')
})

test('cancellation is forwarded and completed scopes release their listeners/timers', async () => {
  const outer = new AbortController()
  const pending = withRequestScope(outer.signal, 1000, signal => new Promise((_, reject) => {
    signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true })
  }))
  outer.abort()
  await expect(pending).rejects.toHaveProperty('name', 'AbortError')
  const next = new AbortController()
  let inner: AbortSignal
  await withRequestScope(next.signal, 10, async signal => { inner = signal })
  next.abort()
  await new Promise(resolve => setTimeout(resolve, 20))
  expect(inner!.aborted).toBe(false)
})
