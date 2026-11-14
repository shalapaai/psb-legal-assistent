import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'

async function sendExample(page: Page) {
  await page.locator('.example-question').click()
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article', { name: 'Ответ ассистента' })).toBeVisible()
}

test.beforeEach(async ({ page }) => {
  await page.goto('/')
})

test('rent answer has two exact sources and unknown revision', async ({ page }, testInfo) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await expect(page.getByRole('heading', { name: 'Разберём ваш юридический вопрос.' })).toBeVisible()
  await sendExample(page)
  await expect(page.getByText('Арендная плата составляет 450 000 рублей в месяц, включая НДС.', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.getByRole('button', { name: 'Закрыть документ' }).click()
  await expect(page.locator('blockquote')).toContainText('не позднее 5-го числа текущего месяца')
  const editions = page.locator('.source-title small')
  await expect(editions).toHaveCount(2)
  for (const edition of await editions.all()) {
    await expect(edition).toBeVisible()
    await expect(edition).toContainText('Редакция не обозначена')
  }
  await page.getByRole('button', { expanded: true }).click()
  await expect(page.locator('blockquote')).toHaveCount(0)
  await expect(page.locator('.user-message')).toHaveCount(1)
  expect(errors).toEqual([])
  mkdirSync('../artifacts/frontend', { recursive: true })
  await page.screenshot({ path: `../artifacts/frontend/chat-${testInfo.project.name}.png`, fullPage: true })
})

test('all seven response states are available without backend requests', async ({ page }) => {
  const unexpected: string[] = []
  page.on('request', request => {
    if (request.method() === 'POST' || request.url().includes('/api/')) unexpected.push(request.url())
  })
  const cases = [
    ['Подтверждённый ответ', 'Ответ по документам'],
    ['Частичный ответ', 'Подтверждена часть ответа'],
    ['Нужно уточнение', 'Нужно уточнение'],
    ['Недостаточно документов', 'Недостаточно документов'],
    ['Правомерная помощь', 'Запрос требует правомерной постановки'],
    ['Вне юридической роли', 'Вопрос вне юридической роли'],
    ['Техническая ошибка', 'Не удалось получить ответ'],
  ]
  for (const [scenario, label] of cases) {
    await page.getByRole('navigation', { name: 'Примеры ответов' }).getByRole('button', { name: scenario, exact: true }).click()
    await sendExample(page)
    await expect(page.locator('.answer-state')).toHaveText(label)
  }
  expect(unexpected).toEqual([])
})

test('cancel and scenario change discard late responses', async ({ page }) => {
  await page.locator('.example-question').click()
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Отменить', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Отменить', exact: true }).click()
  await expect(page.getByText('Ожидание отменено. Вопрос сохранён.')).toBeVisible()
  await page.getByRole('button', { name: 'Повторить вопрос', exact: true }).click()
  await page.getByRole('navigation').getByRole('button', { name: 'Нужно уточнение', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Разберём ваш юридический вопрос.' })).toBeVisible()
  await page.waitForTimeout(800)
  await expect(page.getByRole('article')).toHaveCount(0)
  await expect(page.locator('.user-message')).toHaveCount(0)
})

test('technical error retries without duplicating the question', async ({ page }) => {
  await page.getByRole('navigation').getByRole('button', { name: 'Техническая ошибка' }).click()
  await sendExample(page)
  await expect(page.getByRole('article').locator('.sources')).toHaveCount(0)
  await page.getByRole('button', { name: 'Повторить вопрос' }).click()
  await expect(page.getByRole('article')).toHaveCount(0)
  await expect(page.getByRole('article')).toBeVisible()
  await expect(page.locator('.user-message')).toHaveCount(1)
  await expect(page.locator('.answer-state')).toHaveText('Не удалось получить ответ')
})

test('Enter, Shift+Enter and IME keep correct input behavior', async ({ page }) => {
  const input = page.getByRole('textbox', { name: 'Ваш юридический вопрос' })
  await input.fill('Первая строка')
  await input.press('Shift+Enter')
  await input.press('End')
  await input.type('Вторая строка')
  await expect(input).toHaveValue('Первая строка\nВторая строка')
  await input.dispatchEvent('keydown', { key: 'Enter', code: 'Enter', isComposing: true })
  await expect(page.locator('.user-message')).toHaveCount(0)
  await input.press('Enter')
  await expect(page.locator('.user-message')).toHaveCount(1)
  await expect(input).toHaveValue('')
  await input.fill('Черновик во время ожидания')
  await expect(page.getByRole('button', { name: 'Отправить вопрос', exact: true })).toBeDisabled()
  await expect(page.getByRole('article')).toBeVisible()
  await expect(input).toHaveValue('Черновик во время ожидания')
})

test('new dialog clears state and mobile layout has no page overflow', async ({ page }) => {
  await sendExample(page)
  await page.getByRole('textbox').fill('Черновик')
  await page.getByRole('button', { name: 'Новый диалог' }).click()
  await expect(page.locator('.user-message')).toHaveCount(0)
  await expect(page.getByRole('textbox')).toHaveValue('')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
})

test('user text is rendered literally and clarification keeps same dialog', async ({ page }) => {
  await page.getByRole('navigation').getByRole('button', { name: 'Нужно уточнение', exact: true }).click()
  const question = '<img src=x onerror="window.injected=true">'
  await page.getByRole('textbox').fill(question)
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toBeVisible()
  await expect(page.locator('.user-message p')).toHaveText(question)
  await expect(page.locator('.user-message img')).toHaveCount(0)
  await page.getByRole('article').getByRole('button', { name: 'Уточнить обстоятельства' }).click()
  await expect(page.getByRole('textbox')).toBeFocused()
  await page.getByRole('textbox').fill('Номер договора С-01')
  await page.getByRole('textbox').press('Enter')
  await expect(page.locator('.user-message')).toHaveCount(2)
})

test('answer is copied with its sources and the result is announced', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await page.goto('/')
  await page.locator('.example-question').click()
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await page.getByRole('button', { name: 'Копировать ответ с основаниями' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Скопировано' })).toBeVisible()
  const text = (await page.evaluate(() => navigator.clipboard.readText())).replaceAll('\r\n', '\n')
  expect(text).toContain('Основания:\n[1] ')
  expect(text).toContain('п. 3.2')
  expect(text).not.toContain('passage')
  expect(text).not.toContain('Сохранённый черновик')
})
