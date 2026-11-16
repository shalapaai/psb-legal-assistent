import { expect, test, type Page } from '@playwright/test'
import { serviceReady } from './helpers/service'
import { readFileSync } from 'node:fs'
import type { Answer, Document, Passage } from '../src/shared/contracts'

const data = JSON.parse(readFileSync(new URL('../src/mocks/scenarios.json', import.meta.url), 'utf8'))
const original = data.documents.find((d: Document) => d.document_id === 'lease-a08-2024') as Document
const originalPassages = data.passages.filter((p: Passage) => p.document_id === original.document_id) as Passage[]
const sample = data.cases.find((c: { name: string }) => c.name === 'lease_answered').answer as Answer

function inputs() {
  const document = { ...original, document_id: 'http-source-document', title: 'Источник из HTTP API',
    source_name: 'HTTP-source.txt' }
  const passages = originalPassages.map(p => ({ ...p, document_id: document.document_id,
    passage_id: 'http-' + p.passage_id }))
  const answer = structuredClone(sample)
  answer.sources.forEach(s => { s.document_id = document.document_id; s.passage_id = 'http-' + s.passage_id })
  answer.claims.forEach(c => { c.passage_ids = c.passage_ids.map(id => 'http-' + id) })
  return { document, passages, answer }
}
async function wire(page: Page, fixture: ReturnType<typeof inputs>, documents: string[]) {
  // These source-loading tests exercise the independent context-unavailable path.
  await page.route('**/api/source-context', route => route.fulfill({ status: 503, body: '' }))
  await page.route('**/api/questions', route => route.fulfill({ json: {
    ...fixture.answer, request_id: route.request().postDataJSON().request_id,
  } }))
  await page.route('**/api/documents/*', route => {
    documents.push(route.request().url())
    return route.fulfill({ json: fixture.document })
  })
  await page.route('**/api/passages/*', route => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop()!)
    return route.fulfill({ json: fixture.passages.find(p => p.passage_id === id) })
  })
}
async function ask(page: Page) {
  await page.goto('/')
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Проверить условия по HTTP-источнику')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toBeVisible()
}

test('HTTP metadata, full original and sources load once per document', async ({ page }) => {
  const fixture = inputs(), requests: string[] = []
  fixture.document.version_label = 'Редакция от 01.08.2024'
  fixture.document.valid_from = '2024-08-01'
  fixture.document.valid_to = '2025-03-01'
  fixture.document.applicability = 'Условие из тестового HTTP-контракта.'
  await wire(page, fixture, requests)
  await ask(page)
  await expect(page.locator('.source-title').first()).toContainText(fixture.document.version_label)
  await expect(page.locator('.source-title').first()).not.toContainText('Редакция Редакция')
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Черновик следующего вопроса')
  const trigger = page.getByRole('button', { name: 'Показать основание 2' })
  await trigger.click()
  const panel = page.getByRole('dialog')
  await expect(panel.getByRole('heading', { name: fixture.document.title })).toBeVisible()
  expect(await panel.locator('pre').textContent()).toBe(fixture.document.text)
  const source = fixture.answer.sources[1]
  await expect(panel.locator('mark')).toHaveText(source.quote)
  await expect(panel.locator('.document-metadata')).toContainText('01.03.2025 (не включая дату)')
  if (await panel.locator('.document-details').getAttribute('open') === null) await panel.locator('.document-details > summary').click()
  await panel.getByText('Условия применения из документа').click()
  await expect(panel.locator('.document-applicability')).toContainText(fixture.document.applicability)
  await page.keyboard.press('Escape')
  await expect(trigger).toBeFocused()
  await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toHaveValue('Черновик следующего вопроса')
  expect(requests).toHaveLength(1)
})

test('HTTP quote is highlighted at the correct offset after emoji and a prior duplicate', async ({ page }) => {
  const fixture = inputs(), requests: string[] = []
  const quote = 'не позднее 5-го числа текущего месяца'
  const prefix = `😀\r\n${quote}\r\n`
  fixture.document.text = prefix + fixture.document.text
  fixture.passages.forEach(p => { p.start += Array.from(prefix).length; p.end += Array.from(prefix).length })
  fixture.answer.sources[1].quote = quote
  await wire(page, fixture, requests)
  await ask(page)
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  const panel = page.getByRole('dialog'), pre = panel.locator('pre')
  expect(await pre.textContent()).toBe(fixture.document.text)
  expect(await pre.locator('mark').textContent()).toBe(quote)
  const passage = fixture.passages.find(p => p.passage_id === fixture.answer.sources[1].passage_id)!
  const offset = await pre.evaluate(element => {
    const range = document.createRange(); range.setStart(element, 0)
    range.setEndBefore(element.querySelector('mark')!); return Array.from(range.toString()).length
  })
  expect(offset).toBe(passage.start + Array.from(passage.text.slice(0, passage.text.indexOf(quote))).length)
  const mark = await pre.locator('mark').boundingBox(), scroll = await panel.locator('.document-scroll').boundingBox()
  expect(mark!.y).toBeGreaterThanOrEqual(scroll!.y - 1)
  expect(mark!.y + mark!.height).toBeLessThanOrEqual(scroll!.y + scroll!.height + 1)
})

test('unknown HTTP dates are not presented as a current edition', async ({ page }) => {
  const fixture = inputs(), requests: string[] = []
  Object.assign(fixture.document, { version_label: null, valid_from: null, valid_to: null,
    snapshot_date: null, signed_at: null })
  await wire(page, fixture, requests)
  await ask(page)
  await page.getByRole('button', { name: 'Показать основание 1' }).click()
  const meta = page.getByRole('dialog').locator('.document-metadata')
  await expect(meta).toContainText('Редакция не обозначена')
  await expect(meta).not.toContainText('Действующая редакция')
  await expect(meta.locator('dd').filter({ hasText: /^Не установлена$/ })).toHaveCount(4)
})

test('bad HTTP date on a later answer cannot crash the viewer or overwrite old sources', async ({ page }) => {
  const fixture = inputs(), requests: string[] = [], errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await wire(page, fixture, requests)
  await ask(page)
  fixture.document.valid_from = '2025-02-31'
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Следующий вопрос')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article').last().getByRole('heading', { name: 'Не удалось получить ответ' })).toBeVisible()
  await expect(page.getByRole('article').last().locator('.sources')).toHaveCount(0)
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  await expect(page.getByRole('dialog').getByRole('heading', { name: 'Источник из HTTP API' })).toBeVisible()
  await expect(page.getByRole('dialog').locator('mark')).toHaveText(fixture.answer.sources[1].quote)
  expect(errors).toEqual([])
})

serviceReady()
