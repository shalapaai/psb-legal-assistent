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

async function choose(page: Page, label: string, option: string) {
  await page.getByLabel(label).click()
  await page.getByRole('option', { name: option }).click()
}

const question = (page: Page) => page.getByRole('textbox', { name: 'Ваш юридический вопрос' })

test('the search scope is sent as document_ids, shown with the question and reset by a new dialog', async ({ page }) => {
  await stub(page)
  const queries = await recordQueries(page)
  await page.goto('/')
  const scope = page.getByLabel('Где искать')
  await expect(scope).toHaveText('Вся база документов')
  await scope.click()
  await expect(page.getByRole('listbox').getByRole('option')).toHaveCount(3)
  await expect(page.getByRole('listbox').getByRole('group')).toHaveCount(3)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('listbox')).toHaveCount(0)
  await expect(scope).toBeFocused()
  await question(page).fill('Первый вопрос по всей базе')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toBeVisible()
  expect(queries[0].document_ids).toEqual([])

  await choose(page, 'Где искать', contract.title)
  await expect(scope).toHaveText(contract.title)
  await question(page).fill('Второй вопрос по договору')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toHaveCount(2)
  expect(queries[1].document_ids).toEqual(['doc-contract'])
  await expect(page.locator('.user-message small')).toHaveText('Только: ' + contract.title)

  await page.getByRole('button', { name: 'Новый диалог' }).click()
  await expect(scope).toHaveText('Вся база документов')
})

test('asking about a document from the reader starts a dialog limited to it', async ({ page }) => {
  await stub(page)
  const queries = await recordQueries(page)
  await page.goto('/#/documents/doc-contract')
  await page.getByRole('button', { name: 'Спросить по этому документу' }).click()
  await expect(page).toHaveURL(/#\/$/)
  await expect(page.getByLabel('Где искать')).toHaveText(contract.title)
  await question(page).fill('Что сказано в п. 1.1?')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toBeVisible()
  expect(queries[0].document_ids).toEqual(['doc-contract'])
})

test('the labels sit above the date and scope controls', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  for (const name of ['Дата события', 'Где искать']) {
    const label = await page.locator('.option-label', { hasText: name }).boundingBox()
    const field = await page.getByLabel(name).boundingBox()
    expect(label!.y + label!.height).toBeLessThanOrEqual(field!.y + 1)
  }
})

test('the scope list is operated by keyboard', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  const scope = page.getByLabel('Где искать')
  await scope.focus()
  await page.keyboard.press('ArrowDown')
  await expect(page.getByRole('listbox')).toBeVisible()
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('Enter')
  await expect(scope).toHaveText(law.title)
  await expect(scope).toBeFocused()
  await scope.click()
  await expect(page.getByRole('option', { name: law.title })).toHaveAttribute('aria-selected', 'true')
  await page.mouse.click(5, 5)
  await expect(page.getByRole('listbox')).toHaveCount(0)
})

test('the date is typed or picked in a calendar and can be cleared', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  const date = page.getByLabel('Дата события')
  await date.fill('15082024')
  await expect(date).toHaveValue('15082024')
  await page.getByRole('button', { name: 'Открыть календарь' }).click()
  await expect(page.getByRole('grid', { name: 'Август 2024' })).toBeVisible()
  await expect(page.getByRole('gridcell', { name: '15 августа 2024', exact: true })).toHaveAttribute('aria-selected', 'true')

  await page.getByRole('button', { name: 'Следующий месяц' }).click()
  await page.getByRole('gridcell', { name: '3 сентября 2024', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Выбор даты' })).toHaveCount(0)
  await expect(date).toHaveValue('03.09.2024')
  await expect(date).toBeFocused()

  await page.getByRole('button', { name: 'Открыть календарь' }).click()
  await page.getByRole('button', { name: 'Сентябрь 2024' }).click()
  await page.getByRole('button', { name: 'Предыдущий год' }).click()
  await page.getByRole('button', { name: 'Март', exact: true }).click()
  await expect(page.getByRole('grid', { name: 'Март 2023' })).toBeVisible()
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('Enter')
  await expect(date).toHaveValue(/\d{2}\.03\.2023/)

  await page.getByRole('button', { name: 'Открыть календарь' }).click()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Выбор даты' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Открыть календарь' }).click()
  await page.getByRole('button', { name: 'Сбросить' }).click()
  await expect(date).toHaveValue('')
  await date.fill('31.02.2024')
  await expect(date).toHaveAttribute('aria-invalid', 'true')
  await date.blur()
  await expect(date).toHaveValue('')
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
