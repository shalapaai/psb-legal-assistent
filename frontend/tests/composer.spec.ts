import { expect, test, type Page } from '@playwright/test'

const meta = { source_name: 'файл.txt', version_label: null, valid_from: null, valid_to: null,
  signed_at: null, snapshot_date: null, applicability: null }
const contract = { ...meta, document_id: 'doc-contract', title: 'Договор поставки П-17/2024 Альфа-Трейд', kind: 'company' }
const law = { ...meta, document_id: 'doc-law', title: 'ТК РФ, ст. 70. Испытание при приеме на работу', kind: 'law' }

async function stub(page: Page, health: object | number = { status: 'ready', answer_service_configured: true }) {
  await page.route('**/api/health', route => typeof health === 'number'
    ? route.fulfill({ status: health, body: '' }) : route.fulfill({ json: health }))
  await page.route('**/api/documents', route => route.fulfill({ json: [contract, law] }))
  await page.route('**/api/documents/*', route => route.fulfill({ json: { ...contract, text: 'ДОГОВОР\n1.1. Текст.' } }))
}

async function recordQueries(page: Page) {
  const queries: { document_ids: string[] }[] = []
  await page.route('**/api/questions', route => {
    const query = route.request().postDataJSON()
    queries.push(query)
    return route.fulfill({ status: 503, json: { request_id: query.request_id, status: 'technical_error',
      answer_text: 'Сервис недоступен.', claims: [], sources: [], missing_information: [],
      clarification_question: null, reason: 'Сервис недоступен.' } })
  })
  return queries
}

const question = (page: Page) => page.getByRole('textbox', { name: 'Ваш юридический вопрос' })

test('the search scope is sent as document_ids, shown with the question and reset by a new dialog', async ({ page }) => {
  await stub(page)
  const queries = await recordQueries(page)
  await page.goto('/')
  const scope = page.getByLabel('Где искать')
  await expect(scope.getByRole('option')).toHaveCount(3)
  await expect(scope.locator('optgroup')).toHaveCount(2)
  await question(page).fill('Первый вопрос по всей базе')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toBeVisible()
  expect(queries[0].document_ids).toEqual([])

  await scope.selectOption({ label: contract.title })
  await question(page).fill('Второй вопрос по договору')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toHaveCount(2)
  expect(queries[1].document_ids).toEqual(['doc-contract'])
  await expect(page.locator('.user-message small')).toHaveText('Только: ' + contract.title)

  await page.getByRole('button', { name: 'Новый диалог' }).click()
  await expect(scope).toHaveValue('')
})

test('asking about a document from the reader starts a dialog limited to it', async ({ page }) => {
  await stub(page)
  const queries = await recordQueries(page)
  await page.goto('/#/documents/doc-contract')
  await page.getByRole('button', { name: 'Спросить по этому документу' }).click()
  await expect(page).toHaveURL(/#\/$/)
  await expect(page.getByLabel('Где искать')).toHaveValue('doc-contract')
  await question(page).fill('Что сказано в п. 1.1?')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toBeVisible()
  expect(queries[0].document_ids).toEqual(['doc-contract'])
})

test('the labels sit above the date and scope controls', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  for (const name of ['Дата события', 'Где искать']) {
    const label = await page.locator('.option span', { hasText: name }).boundingBox()
    const field = await page.getByLabel(name).boundingBox()
    expect(label!.y + label!.height).toBeLessThanOrEqual(field!.y + 1)
  }
})

test('a server without a model says so and does not accept questions', async ({ page }) => {
  await stub(page, { status: 'ready', answer_service_configured: false })
  await page.goto('/')
  await expect(page.getByRole('status')).toContainText('Модель не подключена')
  await question(page).fill('Любой вопрос')
  await expect(page.getByRole('button', { name: 'Отправить вопрос', exact: true })).toBeDisabled()
})

test('an unreachable service offers to check again', async ({ page }) => {
  await stub(page, 503)
  await page.goto('/')
  await expect(page.getByRole('status')).toContainText('Сервис ответов не отвечает')
  await page.unroute('**/api/health')
  await page.route('**/api/health', route => route.fulfill({ json: { status: 'ready', answer_service_configured: true } }))
  await page.getByRole('button', { name: 'Проверить снова' }).click()
  await expect(page.getByRole('status')).toHaveCount(0)
  await question(page).fill('Вопрос после восстановления')
  await expect(page.getByRole('button', { name: 'Отправить вопрос', exact: true })).toBeEnabled()
})
