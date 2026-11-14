import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'
import type { Answer } from '../src/shared/contracts'
import { answerForCopy, canCopy } from '../src/features/chat/copy-answer'

const data = JSON.parse(readFileSync(new URL('../src/mocks/scenarios.json', import.meta.url), 'utf8'))
const answerOf = (name: string) => structuredClone(data.cases.find((c: { name: string }) => c.name === name).answer) as Answer

test('copy holds the final claims and their sources only', () => {
  const answer = answerOf('lease_answered')
  const text = answerForCopy(answer, data.documents, data.passages)
  expect(text).toContain(`${answer.claims[0].text} [1]`)
  expect(text).toContain('Основания:\n[1] ')
  expect(text).toContain(`«${answer.sources[1].quote}»`)
  expect(text).toContain('п. 3.2')
  for (const hidden of [answer.request_id, answer.sources[0].passage_id, answer.sources[0].document_id, 'status', '{']) {
    expect(text).not.toContain(hidden)
  }
})

test('partial answer keeps what is not established, and unresolved sources are not quoted', () => {
  const answer = answerOf('partial')
  const text = answerForCopy(answer, data.documents, data.passages)
  expect(text).toContain('Что пока не установлено:\n- ' + answer.missing_information[0])
  const broken = { ...answer, sources: answer.sources.map(s => ({ ...s, passage_id: 'missing' })) }
  const fallback = answerForCopy(broken, data.documents, data.passages)
  expect(fallback).toContain('[1] Источник не найден в базе знаний')
  expect(fallback).not.toContain('«')
})

test('line breaks inside claims are flattened so the text reads outside the app', () => {
  const answer = answerOf('answered')
  answer.claims[0].text = 'Оплата\n  в течение\t10 дней.'
  expect(answerForCopy(answer, data.documents, data.passages).split('\n')[0]).toMatch(/^Оплата в течение 10 дней\./)
})

test('technical errors and refusals without claims offer no copy', () => {
  expect(canCopy(answerOf('technical_error'))).toBe(false)
  expect(canCopy(answerOf('lease_answered'))).toBe(true)
  expect(canCopy(answerOf('partial'))).toBe(true)
})
