import { expect, test, type Page, type Route } from '@playwright/test'
import { serviceReady } from './helpers/service'
import { readFileSync } from 'node:fs'

const data = JSON.parse(readFileSync(new URL('../src/mocks/scenarios.json', import.meta.url), 'utf8'))
const example = data.cases[0]
const document = { ...data.documents.find((d: { document_id: string }) => d.document_id === 'lease-a08-2024'),
  document_id: 'http-document', title: 'Документ из HTTP API' }
const passages = data.passages.filter((p: { document_id: string }) => p.document_id === 'lease-a08-2024')
  .map((p: { passage_id: string }) => ({ ...p, document_id: document.document_id, passage_id: 'http-' + p.passage_id }))

function response(requestId: string) {
  const answer = structuredClone(example.answer)
  answer.request_id = requestId
  for (const claim of answer.claims) claim.passage_ids = claim.passage_ids.map((pid: string) => 'http-' + pid)
  for (const source of answer.sources) {
    source.passage_id = 'http-' + source.passage_id
    source.document_id = document.document_id
  }
  return answer
}

async function sources(page: Page, missing = false) {
  await page.route('**/api/source-context', route => route.fulfill({ status: 503, body: '' }))
  await page.route('**/api/documents/*', route => route.fulfill({ status: missing ? 404 : 200, json: document }))
  await page.route('**/api/passages/*', route => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop()!)
    return route.fulfill({ json: passages.find((p: { passage_id: string }) => p.passage_id === id) })
  })
}

async function submit(page: Page, question = 'Свободный вопрос для API') {
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill(question)
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
}

test('live chat posts Query and opens sources obtained from HTTP rather than fixtures', async ({ page }) => {
  const requests: Record<string, unknown>[] = []
  await page.route('**/api/questions', route => {
    const body = route.request().postDataJSON()
    requests.push(body)
    return route.fulfill({ json: response(body.request_id) })
  })
  await sources(page)
  await page.goto('/')
  await expect(page.getByRole('navigation', { name: 'Примеры ответов' })).toHaveCount(0)
  await submit(page)
  await expect(page.getByRole('article')).toBeVisible()
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('heading', { name: 'Документ из HTTP API' })).toBeVisible()
  expect(await dialog.locator('pre').textContent()).toBe(document.text)
  await page.getByRole('button', { name: 'Закрыть документ' }).click()
  await submit(page, 'Уточнение в том же диалоге')
  await expect(page.getByRole('article')).toHaveCount(2)
  expect(requests[0].question).toBe('Свободный вопрос для API')
  expect(requests[0].history).toEqual([])
  expect(requests[1].history).toHaveLength(2)
})

test('HTTP failure shows technical error and retry reuses the original request', async ({ page }) => {
  const requests: { request_id: string; question: string }[] = []
  await page.route('**/api/questions', route => {
    const body = route.request().postDataJSON()
    requests.push(body)
    return route.fulfill(requests.length === 1 ? { status: 503, json: { detail: 'private-provider-error' } }
      : { json: response(body.request_id) })
  })
  await sources(page)
  await page.goto('/')
  await submit(page)
  await expect(page.getByRole('heading', { name: 'Не удалось получить ответ' })).toBeVisible()
  await expect(page.getByRole('article')).not.toContainText('private-provider-error')
  await expect(page.getByRole('article').locator('.sources')).toHaveCount(0)
  await page.getByRole('button', { name: 'Повторить вопрос' }).click()
  await expect(page.locator('.sources')).toBeVisible()
  expect(requests[0]).toEqual(requests[1])
  await expect(page.locator('.user-message')).toHaveCount(1)
})

for (const fault of ['bad response', 'missing source']) {
  test(`${fault} never shows a ready or fixture answer`, async ({ page }) => {
    await page.route('**/api/questions', (route: Route) => route.fulfill({
      json: fault === 'bad response' ? { status: 'answered', claims: [{}] }
        : response(route.request().postDataJSON().request_id),
    }))
    await sources(page, true)
    await page.goto('/')
    await submit(page)
    await expect(page.getByRole('heading', { name: 'Не удалось получить ответ' })).toBeVisible()
    await expect(page.getByRole('article').locator('.sources')).toHaveCount(0)
    await expect(page.getByRole('article')).not.toContainText('450 000')
  })
}


test('long conversation stays within the UTF-8 request budget', async ({ page }) => {
  const sizes: number[] = []
  await page.route('**/api/questions', route => {
    const body = route.request().postDataJSON()
    sizes.push(Buffer.byteLength(route.request().postData()!, 'utf8'))
    const answer = response(body.request_id)
    answer.answer_text = 'я'.repeat(9000)
    return route.fulfill({ json: answer })
  })
  await sources(page)
  await page.goto('/')
  for (let i = 1; i <= 10; i++) {
    await submit(page, 'Вопрос ' + i)
    await expect(page.getByRole('article')).toHaveCount(i)
  }
  expect(sizes).toHaveLength(10)
  expect(Math.max(...sizes)).toBeLessThanOrEqual(100_000)
  await expect(page.getByRole('heading', { name: 'Не удалось получить ответ' })).toHaveCount(0)
})

test('a failed next request cannot present the previous answer or a draft as new', async ({ page }) => {
  let calls = 0
  await page.route('**/api/questions', route => {
    const body = route.request().postDataJSON()
    calls++
    return route.fulfill({ json: calls === 1 ? response(body.request_id) : {
      ...response(body.request_id), claims: [], sources: [], draft: 'INTERNAL_DRAFT_NEVER_RENDER',
    } })
  })
  await sources(page)
  await page.goto('/')
  await submit(page, 'Первый вопрос')
  await expect(page.locator('.sources')).toHaveCount(1)
  await submit(page, 'Другой вопрос с повреждённым ответом')
  await expect(page.getByRole('article')).toHaveCount(2)
  const last = page.getByRole('article').last()
  await expect(last.getByRole('heading', { name: 'Не удалось получить ответ' })).toBeVisible()
  await expect(last.locator('.sources')).toHaveCount(0)
  await expect(last).not.toContainText('450 000')
  await expect(page.locator('body')).not.toContainText('INTERNAL_DRAFT_NEVER_RENDER')
  await expect(page.locator('.sources')).toHaveCount(1)
})

test('new conversation discards a delayed live response and starts without old history', async ({ page }) => {
  let release!: () => void
  let started!: () => void
  const held = new Promise<void>(resolve => { release = resolve })
  const received = new Promise<void>(resolve => { started = resolve })
  const requests: { request_id: string; history: unknown[] }[] = []
  await page.route('**/api/questions', async route => {
    const body = route.request().postDataJSON()
    requests.push(body)
    if (requests.length === 1) { started(); await held }
    await route.fulfill({ json: response(body.request_id) }).catch(() => {})
  })
  await sources(page)
  await page.goto('/')
  await submit(page, 'Старый вопрос')
  await received
  await expect(page.getByRole('status')).toBeVisible()
  await page.getByRole('button', { name: 'Новый диалог' }).click()
  release()
  await submit(page, 'Новый независимый вопрос')
  await expect(page.getByRole('article')).toHaveCount(1)
  await expect(page.locator('.user-message')).toHaveCount(1)
  await expect(page.locator('.user-message')).toContainText('Новый независимый вопрос')
  expect(requests[1].history).toEqual([])
  expect(requests[0].request_id).not.toBe(requests[1].request_id)
})

test('valid technical_error contract on 503 retains the safe server explanation', async ({ page }) => {
  await page.route('**/api/questions', route => route.fulfill({ status: 503, json: {
    request_id: route.request().postDataJSON().request_id, status: 'technical_error',
    answer_text: 'Не удалось подтвердить ответ по источникам.', claims: [], sources: [],
    missing_information: [], clarification_question: null, reason: 'Не удалось подтвердить ответ по источникам.',
  } }))
  await page.goto('/')
  await submit(page)
  await expect(page.getByRole('article')).toContainText('Не удалось подтвердить ответ по источникам.')
  await expect(page.getByRole('button', { name: 'Повторить вопрос' })).toBeVisible()
  await expect(page.locator('.sources')).toHaveCount(0)
})

serviceReady()
