import { expect, test, type Page } from '@playwright/test'
import { serviceReady } from './helpers/service'
import type { Answer, Document, Query } from '../src/shared/contracts'
import type { PeriodState, SourceContext } from '../src/shared/api/source-context'

// Deliberately synthetic HTTP fixtures; corpus-backed scenarios run in test:stack.
function regulation(): Document {
  return { document_id: 'temporal-source', title: 'Регламент (HTTP-тест)', source_name: 'regulation.txt',
    text: 'Редакция от 10.01.2023.\n2.4. Договоры свыше 10 млн рублей требуют одобрения.',
    kind: 'company', version_label: 'Редакция от 10.01.2023', signed_at: null,
    valid_from: null, valid_to: '2025-03-01', snapshot_date: null, applicability: null }
}
function assessment(query: Query, document: Document, state: PeriodState = 'candidate_subject_to_conditions',
  day = '2024-08-01'): SourceContext {
  return { request_id: query.request_id, date_uncertainties: [], preferred_company_editions: [],
    periods: [{ first_day: day, last_day: day, precision: 'day', role: 'event', source: 'question', relation: 'within' }],
    document_states: [{ document_id: document.document_id, period_states: [state], specification_condition: null }] }
}
async function wire(page: Page, document: Document, respond: (query: Query, index: number) => unknown | Promise<unknown>) {
  const calls: Query[] = []
  const passage = { passage_id: 'temporal-passage', document_id: document.document_id,
    text: document.text, start: 0, end: Array.from(document.text).length, locator: 'п. 2.4' }
  await page.route('**/api/questions', route => {
    const query: Query = route.request().postDataJSON()
    const answer: Answer = { request_id: query.request_id, status: 'answered', answer_text: document.text,
      claims: [{ text: document.text, passage_ids: [passage.passage_id] }],
      sources: [{ document_id: document.document_id, passage_id: passage.passage_id, quote: document.text }],
      missing_information: [], clarification_question: null, reason: null }
    return route.fulfill({ json: answer })
  })
  await page.route('**/api/documents/*', route => route.fulfill({ json: document }))
  await page.route('**/api/passages/*', route => route.fulfill({ json: passage }))
  await page.route('**/api/source-context', async route => {
    const query: Query = route.request().postDataJSON()
    const index = calls.push(query) - 1
    const value = await respond(query, index)
    await route.fulfill(typeof value === 'number' ? { status: value, body: 'PRIVATE_CONTEXT_ERROR' } : { json: value }).catch(() => {})
  })
  return calls
}
async function ask(page: Page, question: string) {
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill(question)
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
}

test('historical edition has an event explanation shared by its card and viewer', async ({ page }) => {
  const document = regulation()
  const calls = await wire(page, document, query => assessment(query, document))
  await page.goto('/')
  await ask(page, 'Согласование договора 01.08.2024.')
  const card = page.locator('.source-card')
  await expect(card).toContainText('Историческая основа ответа')
  await expect(card).toContainText(document.version_label!)
  await card.getByText('Даты и условия применения', { exact: true }).click()
  await expect(card).toContainText('Событие: 01.08.2024')
  await expect(card).toContainText('01.03.2025 (не включая дату)')
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Сохранённый черновик')
  const trigger = page.getByRole('button', { name: 'Показать основание 1', exact: true })
  await trigger.click()
  const panel = page.getByRole('dialog')
  await expect(panel).toContainText('Историческая основа ответа')
  await expect(panel).toContainText('Событие: 01.08.2024')
  expect(await panel.locator('pre').textContent()).toBe(document.text)
  await page.keyboard.press('Escape')
  await expect(trigger).toBeFocused()
  await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toHaveValue('Сохранённый черновик')
  expect(calls).toHaveLength(1)
  expect(calls[0].document_ids).toEqual([document.document_id])
})

test('the same source keeps different temporal contexts for different answers', async ({ page }) => {
  const document = regulation()
  Object.assign(document, { version_label: null, valid_from: '2025-04-21', valid_to: null, signed_at: '2025-04-15',
    applicability: 'С 21 апреля 2025 г. до подписания договора проводится проверка.' })
  const calls = await wire(page, document, (query, index) => assessment(query, document,
    index === 0 ? 'not_yet_effective' : 'candidate_subject_to_conditions', index === 0 ? '2025-04-20' : '2025-04-21'))
  await page.goto('/')
  await ask(page, 'Согласование 20.04.2025.')
  const first = page.getByRole('article').first()
  await expect(first).toContainText('До указанного начала действия')
  await ask(page, 'А 21.04.2025?')
  await expect(page.getByRole('article').last()).toContainText('Совпадает по известному периоду')
  await expect(first).toContainText('До указанного начала действия')
  await first.getByRole('button', { name: 'Показать основание 1', exact: true }).click()
  const panel = page.getByRole('dialog')
  await expect(panel).toContainText('Событие: 20.04.2025')
  await expect(panel.locator('.document-metadata').locator('div').filter({ hasText: 'Дата подписания' })).toContainText('15.04.2025')
  await expect(panel.locator('.document-metadata').locator('div').filter({ hasText: 'Начало действия' })).toContainText('21.04.2025')
  expect(calls).toHaveLength(2)
  expect(calls[1].history).toHaveLength(2)
})

test('strict amendment boundary is visible along with its original condition', async ({ page }) => {
  const document = regulation()
  Object.assign(document, { version_label: null, valid_from: '2024-09-03', valid_to: null, signed_at: '2024-09-03',
    applicability: 'Новый адрес применяется к партиям, спецификации на которые подписаны после 1 октября 2024 г.' })
  await wire(page, document, (query, index) => {
    const result = assessment(query, document, 'candidate_subject_to_conditions', index === 0 ? '2024-10-01' : '2024-10-02')
    result.periods[0].role = 'specification'
    result.document_states[0].specification_condition = { field: 'specification_signed_at', operator: 'gt', boundary: '2024-10-01',
      state: 'evaluated', period_states: [{ period_index: 0, state: index === 0 ? 'not_met' : 'met' }] }
    return result
  })
  await page.goto('/')
  await ask(page, 'Спецификация подписана 1 октября 2024 года.')
  const first = page.getByRole('article').first()
  await expect(first).toContainText('Проверьте условие по дате спецификации')
  await first.getByText('Даты и условия применения', { exact: true }).click()
  await expect(first).toContainText(document.applicability!)
  await expect(first).toContainText('условие по дате не выполнено')
  await ask(page, 'Спецификация подписана 2 октября 2024 года.')
  const second = page.getByRole('article').last()
  await expect(second).toContainText('Совпадает по известному периоду')
  await second.getByText('Даты и условия применения', { exact: true }).click()
  await expect(second).toContainText('условие по дате выполнено')
})

test('delivery date cannot stand in for a missing specification date', async ({ page }) => {
  const document = regulation()
  Object.assign(document, { version_label: null, valid_from: '2024-09-03', valid_to: null,
    signed_at: '2024-09-03', applicability: 'Применяется к спецификациям, подписанным после 1 октября 2024 г.' })
  await wire(page, document, query => {
    const result = assessment(query, document, 'candidate_subject_to_conditions', '2024-11-05')
    result.periods[0].role = 'delivery'
    result.document_states[0].specification_condition = { field: 'specification_signed_at', operator: 'gt',
      boundary: '2024-10-01', state: 'requires_specification_date', period_states: [] }
    return result
  })
  await page.goto('/')
  await ask(page, 'Поставка 5 ноября 2024 года. Какой адрес?')
  await expect(page.locator('.source-card')).toContainText('Нужна дата подписания спецификации')
  await page.getByRole('button', { name: 'Показать основание 1', exact: true }).click()
  const panel = page.getByRole('dialog')
  await expect(panel).toContainText('Поставка: 05.11.2024')
  await expect(panel).toContainText('Дата подписания спецификации не указана')
  await expect(panel.locator('.source-applicability')).not.toContainText('условие по дате выполнено')
  if (await panel.locator('.document-details').getAttribute('open') === null) await panel.locator('.document-details > summary').click()
  await panel.getByText('Условия применения из документа', { exact: true }).click()
  await expect(panel.locator('.document-applicability')).toContainText(document.applicability!)
})

test('a missing event date stays unknown despite known edition dates', async ({ page }) => {
  const document = regulation()
  await wire(page, document, query => ({ ...assessment(query, document), periods: [],
    document_states: [{ document_id: document.document_id, period_states: [], specification_condition: null }] }))
  await page.goto('/')
  await ask(page, 'Как согласовать договор?')
  await expect(page.locator('.source-card')).toContainText('Дата события не установлена')
  await expect(page.locator('.source-card')).not.toContainText('Историческая основа ответа')
})

test('unknown validity does not become current from a signature, filename or browser clock', async ({ page }) => {
  const document = regulation()
  Object.assign(document, { version_label: null, valid_from: null, valid_to: null,
    signed_at: '2024-08-01', source_name: 'действующая_2040.txt' })
  await page.clock.setFixedTime(new Date('2040-01-01T12:00:00Z'))
  await wire(page, document, query => assessment(query, document, 'validity_not_established'))
  await page.goto('/')
  await ask(page, 'Договор на 01.08.2024.')
  await expect(page.locator('.source-card')).toContainText('Действие на дату не установлено')
  await page.getByRole('button', { name: 'Показать основание 1', exact: true }).click()
  const panel = page.getByRole('dialog')
  await expect(panel.locator('.document-metadata')).toContainText('Редакция не обозначена')
  await expect(panel.locator('.document-metadata div').filter({ hasText: 'Начало действия' })).toContainText('Не установлена')
  await expect(panel).not.toContainText('Действующая редакция')
  await expect(panel.locator('.source-applicability')).not.toContainText('Совпадает по известному периоду')
})

test('law snapshot date is labelled only as an export date', async ({ page }) => {
  const document = regulation()
  Object.assign(document, { kind: 'law', version_label: null, valid_from: null, valid_to: null,
    signed_at: null, snapshot_date: '2026-10-10' })
  await wire(page, document, query => assessment(query, document, 'snapshot_does_not_establish_validity', '2020-01-01'))
  await page.goto('/')
  await ask(page, 'Норма в 2020 году?')
  await expect(page.locator('.source-card')).toContainText('Текст закона из базы')
  await expect(page.locator('.source-card')).toContainText('а не начало действия закона')
  await page.getByRole('button', { name: 'Показать основание 1', exact: true }).click()
  const metadata = page.getByRole('dialog').locator('.document-metadata')
  await expect(metadata.locator('div').filter({ hasText: 'Дата выгрузки' })).toContainText('10.10.2026')
  await expect(metadata.locator('div').filter({ hasText: 'Начало действия' })).toContainText('Не установлена')
})

for (const fault of ['HTTP failure', 'wrong answer id', 'invented approval']) {
  test(`${fault} leaves the answer and original available without an applicability claim`, async ({ page }) => {
    const document = regulation()
    await wire(page, document, query => {
      if (fault === 'HTTP failure') return 503
      const result = assessment(query, document)
      if (fault === 'wrong answer id') result.request_id = 'another-question'
      else Object.assign(result.document_states[0], { period_states: ['approved'] })
      return result
    })
    await page.goto('/')
    await ask(page, 'Согласование 01.08.2024.')
    await expect(page.getByRole('article')).toHaveClass(/answer-answered/)
    await expect(page.locator('.source-card')).toContainText('Пояснение применимости недоступно')
    await page.getByRole('button', { name: 'Показать основание 1', exact: true }).click()
    const panel = page.getByRole('dialog')
    expect(await panel.locator('pre').textContent()).toBe(document.text)
    await expect(panel).not.toContainText('Историческая основа ответа')
    await expect(panel).not.toContainText('PRIVATE_CONTEXT_ERROR')
  })
}

test('a late context response cannot enter the next conversation', async ({ page }) => {
  const document = regulation()
  let release!: () => void
  const held = new Promise<void>(resolve => { release = resolve })
  const calls = await wire(page, document, async (query, index) => {
    if (index === 0) { await held; return assessment(query, document) }
    return assessment(query, document, 'no_longer_effective', '2025-03-01')
  })
  await page.goto('/')
  await ask(page, 'Согласование 01.08.2024.')
  await expect.poll(() => calls.length).toBe(1)
  await expect(page.locator('.source-card')).toContainText('Пояснение даты загружается')
  await page.getByRole('button', { name: 'Новый диалог', exact: true }).click()
  await ask(page, 'Согласование 01.03.2025.')
  await expect(page.locator('.source-card')).toContainText('После указанного окончания действия редакции')
  release()
  await expect(page.getByRole('article')).toHaveCount(1)
  await expect(page.locator('.source-card')).not.toContainText('Историческая основа ответа')
  expect(calls[1].history).toEqual([])
})

test('a period crossing an edition change asks for precision rather than showing approval', async ({ page }) => {
  const document = regulation()
  await wire(page, document, query => {
    const result = assessment(query, document, 'period_crosses_change', '2025-01-01')
    Object.assign(result.periods[0], { last_day: '2025-12-31', precision: 'year' })
    return result
  })
  await page.goto('/')
  await ask(page, 'Договоры согласовывали в 2025 году.')
  await expect(page.locator('.source-card')).toContainText('нужна более точная дата')
  await expect(page.locator('.source-card')).not.toContainText('Историческая основа ответа')
})

serviceReady()
