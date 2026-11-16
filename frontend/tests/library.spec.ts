import { expect, test, type Page } from '@playwright/test'
import { serviceReady } from './helpers/service'

const meta = { source_name: 'файл.txt', version_label: null, valid_from: null, valid_to: null,
  signed_at: null, snapshot_date: null, applicability: null }
const contract = { ...meta, document_id: 'doc-contract', title: 'Договор поставки П-17/2024 Альфа-Трейд', kind: 'company' }
const old = { ...meta, document_id: 'doc-old', title: 'Регламент ред 2023', kind: 'company',
  version_label: 'Редакция от 10.01.2023', valid_to: '2025-03-01' }
const law = { ...meta, document_id: 'doc-law', title: 'ТК РФ, ст. 70. Испытание при приеме на работу', kind: 'law' }
const texts: Record<string, string> = {
  'doc-contract': 'ДОГОВОР ПОСТАВКИ\n1.1. Поставщик обязуется передать товар.',
  'doc-old': 'РЕГЛАМЕНТ\n2.4. Свыше 10 000 000 рублей — генеральный директор.',
  'doc-law': 'Статья 70. Испытание при приеме на работу',
}

async function stub(page: Page) {
  await page.route('**/api/documents', route => route.fulfill({ json: [contract, old, law] }))
  await page.route('**/api/documents/*', route => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop()!)
    const summary = [contract, old, law].find(item => item.document_id === id)
    return route.fulfill(summary ? { json: { ...summary, text: texts[id] } } : { status: 404, body: '' })
  })
}

test('documents are grouped, readable in full and addressable by URL', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  await page.getByRole('link', { name: 'База документов' }).click()
  await expect(page.getByRole('heading', { name: 'База документов' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Документы компании' }).getByRole('link')).toHaveCount(2)
  await expect(page.getByRole('region', { name: 'Законы' }).getByRole('link')).toHaveCount(1)
  await expect(page.getByRole('link', { name: /Регламент ред 2023/ })).toContainText('утратил силу')

  await page.getByRole('link', { name: /Регламент ред 2023/ }).click()
  await expect(page).toHaveURL(/#\/documents\/doc-old$/)
  await expect(page.getByRole('heading', { name: 'Регламент ред 2023' })).toBeVisible()
  await expect(page.getByLabel('Полный текст документа')).toHaveText(texts['doc-old'])
  await expect(page.getByRole('link', { name: 'Открыть исходный текст' })).toHaveAttribute('href', '/api/documents/doc-old/original')

  await page.reload()
  await expect(page.getByLabel('Полный текст документа')).toHaveText(texts['doc-old'])
  await page.getByRole('link', { name: 'Все документы' }).click()
  await expect(page.getByRole('heading', { name: 'База документов' })).toBeVisible()
  await page.getByRole('button', { name: 'Новый диалог' }).click()
  await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'База документов' })).toHaveCount(0)
})

test('the list is searched by title, number and article', async ({ page }) => {
  await stub(page)
  await page.goto('/#/documents')
  const links = page.getByRole('region').getByRole('link')
  await expect(links).toHaveCount(3)
  const search = page.getByRole('searchbox', { name: 'Поиск по названию документа' })
  await search.fill('п-17')
  await expect(links).toHaveCount(1)
  await expect(links.first()).toContainText('Договор поставки')
  await search.fill('ст. 70')
  await expect(links).toHaveText([/ТК РФ, ст. 70/])
  await search.fill('регламент 2023')
  await expect(links).toHaveCount(1)
  await search.fill('несуществующий')
  await expect(page.getByRole('status')).toContainText('Ничего не найдено')
  await search.fill('')
  await expect(links).toHaveCount(3)
})

test('an unreachable list and an unknown document offer a retry', async ({ page }) => {
  let failing = true
  await page.route('**/api/documents', route => failing
    ? route.fulfill({ status: 503, body: '' }) : route.fulfill({ json: [contract] }))
  await page.route('**/api/documents/*', route => route.fulfill({ status: 404, body: '' }))
  await page.goto('/#/documents')
  await expect(page.getByRole('alert')).toContainText('Не удалось загрузить список документов')
  failing = false
  await page.getByRole('button', { name: 'Повторить' }).click()
  await expect(page.getByRole('link', { name: /Договор поставки/ })).toBeVisible()
  await page.goto('/#/documents/missing')
  await expect(page.getByRole('alert')).toContainText('Не удалось загрузить документ')
})

test('the event date goes into the Query, is shown with the question and is cleared by a new dialog', async ({ page }) => {
  const queries: { event_date: string | null }[] = []
  await page.route('**/api/questions', route => {
    const query = route.request().postDataJSON()
    queries.push(query)
    return route.fulfill({ status: 503, json: { request_id: query.request_id, status: 'technical_error',
      answer_text: 'Сервис недоступен.', claims: [], sources: [], missing_information: [],
      clarification_question: null, reason: 'Сервис недоступен.' } })
  })
  await page.goto('/')
  const question = page.getByRole('textbox', { name: 'Ваш юридический вопрос' })
  await question.fill('Нужно ли одобрение генерального директора?')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toBeVisible()
  expect(queries[0].event_date).toBeNull()
  await expect(page.locator('.user-message small')).toHaveCount(0)

  await page.getByLabel('Дата события').fill('15.08.2024')
  await question.fill('А по регламенту?')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toHaveCount(2)
  expect(queries[1].event_date).toBe('2024-08-15')
  await expect(page.locator('.user-message small')).toHaveText('Дата события: 15.08.2024')

  await page.getByRole('button', { name: 'Новый диалог' }).click()
  await expect(page.getByLabel('Дата события')).toHaveValue('')
})

serviceReady()
