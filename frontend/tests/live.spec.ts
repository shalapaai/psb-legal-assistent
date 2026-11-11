import { expect, test, type Page, type Route } from '@playwright/test'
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
  await page.route('**/api/documents/*', route => route.fulfill({ status: missing ? 404 : 200, json: document }))
  await page.route('**/api/passages/*', route => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop()!)
    return route.fulfill({ json: passages.find((p: { passage_id: string }) => p.passage_id === id) })
  })
}

async function submit(page: Page, question = 'Свободный вопрос для API') {
  await page.getByRole('textbox').fill(question)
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
