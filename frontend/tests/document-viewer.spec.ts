import { expect, test, type Page } from '@playwright/test'
import { mkdirSync, readFileSync } from 'node:fs'

const original = JSON.parse(readFileSync(new URL('../src/mocks/scenarios.json', import.meta.url), 'utf8'))
const leaseId = 'lease-a08-2024'
const passageId = 'lease-a08-2024-p3.2'
const fullDocument = original.documents.find((item: { document_id: string }) => item.document_id === leaseId)
const targetPassage = original.passages.find((item: { passage_id: string }) => item.passage_id === passageId)

async function loadExample(page: Page) {
  await page.goto('/')
  await page.locator('.example-question').click()
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toBeVisible()
}

async function replaceCatalog(page: Page, data: typeof original) {
  await page.route(/\/src\/mocks\/scenarios\.json(?:\?.*)?$/, route => route.fulfill({
    contentType: 'application/javascript', body: `export default ${JSON.stringify(data)}`,
  }))
}

test('full original and exact highlighted passage open without losing chat or draft', async ({ page }, testInfo) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await loadExample(page)
  await page.getByRole('textbox').fill('Сохранённый черновик')
  const trigger = page.getByRole('button', { name: 'Показать основание 2' })
  await trigger.click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  expect(await dialog.locator('.document-text').textContent()).toBe(fullDocument.text)
  await expect(dialog.locator('mark')).toHaveText(targetPassage.text)
  await expect(dialog.locator('.document-selection')).toContainText('п. 3.2')
  await expect(dialog.locator('.document-metadata')).toContainText('Редакция не обозначена')
  await expect(dialog.locator('.document-metadata')).toContainText('01.08.2024')
  const markBox = await dialog.locator('mark').boundingBox()
  const scrollBox = await dialog.locator('.document-scroll').boundingBox()
  expect(markBox!.y).toBeGreaterThanOrEqual(scrollBox!.y)
  expect(markBox!.y + markBox!.height).toBeLessThanOrEqual(scrollBox!.y + scrollBox!.height)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  if (testInfo.project.name === 'desktop') {
    const chatBox = await page.locator('.workspace').boundingBox()
    const viewerBox = await dialog.boundingBox()
    expect(viewerBox!.x).toBeGreaterThanOrEqual(chatBox!.x + chatBox!.width - 1)
    await expect(dialog).toHaveAttribute('aria-modal', 'false')
  } else {
    await expect(dialog).toHaveAttribute('aria-modal', 'true')
    const panel = await dialog.boundingBox()
    expect(panel!.y).toBe(0)
    expect(panel!.height).toBe(page.viewportSize()!.height)
    expect(await page.locator('#question').evaluate(input => {
      input.focus()
      return document.activeElement !== input
    })).toBe(true)
  }
  mkdirSync('../artifacts/frontend', { recursive: true })
  await page.screenshot({ path: `../artifacts/frontend/viewer-${testInfo.project.name}.png`, fullPage: testInfo.project.name === 'desktop' })
  await dialog.getByRole('button', { name: 'Закрыть документ' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page.getByRole('textbox')).toHaveValue('Сохранённый черновик')
  await expect(page.locator('.user-message')).toHaveCount(1)
  await expect(trigger).toBeFocused()
  expect(errors).toEqual([])
})

test('source cards switch to another exact passage and Escape returns focus', async ({ page }) => {
  await loadExample(page)
  const trigger = page.getByRole('button', { name: 'Открыть документ основания 1' })
  await trigger.click()
  await expect(page.getByRole('dialog').locator('mark')).toContainText('450 000')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(trigger).toBeFocused()
  await page.getByRole('button', { name: 'Открыть документ основания 2' }).click()
  await expect(page.getByRole('dialog').locator('mark')).toHaveText(targetPassage.text)
  await expect(page.getByRole('dialog').locator('mark')).toHaveCount(1)
})

for (const fault of ['missing passage', 'missing document', 'bad offsets', 'forged quote']) {
  test(`${fault} shows a recoverable error and no false highlight`, async ({ page }) => {
    const data = structuredClone(original)
    if (fault === 'missing passage') data.passages = data.passages.filter((p: { passage_id: string }) => p.passage_id !== passageId)
    if (fault === 'missing document') data.documents = data.documents.filter((d: { document_id: string }) => d.document_id !== leaseId)
    if (fault === 'bad offsets') {
      const p = data.passages.find((p: { passage_id: string }) => p.passage_id === passageId)
      p.start += 1
      p.end += 1
    }
    if (fault === 'forged quote') data.cases[0].answer.sources[1].quote = 'Неподтверждённый срок 90 дней.'
    await replaceCatalog(page, data)
    await loadExample(page)
    await page.getByRole('button', { name: 'Показать основание 2' }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByRole('heading', { name: 'Источник недоступен' })).toBeVisible()
    await expect(dialog.getByRole('alert')).toBeVisible()
    await expect(dialog.locator('mark')).toHaveCount(0)
    await expect(dialog.locator('.document-text')).toHaveCount(0)
    await dialog.getByRole('button', { name: 'Вернуться к ответу' }).click()
    await expect(page.locator('.user-message')).toHaveCount(1)
    await expect(page.getByRole('button', { name: 'Показать основание 2' })).toBeFocused()
  })
}

test('emoji, CRLF and duplicate quotation do not shift the selected occurrence', async ({ page }) => {
  const data = structuredClone(original)
  const prefix = `😀\r\n${targetPassage.text}\r\n`
  const document = data.documents.find((d: { document_id: string }) => d.document_id === leaseId)
  document.text = prefix + document.text
  for (const passage of data.passages) {
    if (passage.document_id === leaseId) {
      passage.start += Array.from(prefix).length
      passage.end += Array.from(prefix).length
    }
  }
  await replaceCatalog(page, data)
  await loadExample(page)
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  const pre = page.getByRole('dialog').locator('pre')
  expect(await pre.textContent()).toBe(document.text)
  expect(await pre.locator('mark').textContent()).toBe(targetPassage.text)
  const selectedOffset = await pre.evaluate(element => {
    const range = document.createRange()
    range.setStart(element, 0)
    range.setEndBefore(element.querySelector('mark')!)
    return Array.from(range.toString()).length
  })
  expect(selectedOffset).toBe(targetPassage.start + Array.from(prefix).length)
})

test('resize changes modality and keeps keyboard focus inside mobile panel', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await loadExample(page)
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  await expect(page.getByRole('dialog')).toHaveAttribute('aria-modal', 'false')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(page.getByRole('dialog')).toHaveAttribute('aria-modal', 'true')
  await page.keyboard.press('Tab')
  await expect(page.getByRole('dialog').locator(':focus')).toHaveCount(1)
  await page.keyboard.press('Tab')
  await expect(page.getByRole('dialog').locator(':focus')).toHaveCount(1)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('textbox')).toBeVisible()
})

test('new dialog and scenario switch clear the previous document panel', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await loadExample(page)
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  await page.getByRole('navigation').getByRole('button', { name: 'Нужно уточнение', exact: true }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('article')).toHaveCount(0)
  await page.getByRole('navigation').getByRole('button', { name: 'Аренда: сумма и срок', exact: true }).click()
  await page.locator('.example-question').click()
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  await page.getByRole('button', { name: 'Новый диалог' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('.user-message')).toHaveCount(0)
})

test('quote context marks the parent clause without rewording the original', async ({ page }) => {
  await loadExample(page)
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.locator('mark')).toHaveText(targetPassage.text)
  await expect(dialog.locator('[data-context="parent"]')).toHaveText('3. Арендная плата')
  const legend = dialog.getByRole('group', { name: 'Контекст основания в тексте' })
  await expect(legend.getByRole('button', { name: 'Родительский пункт' })).toBeVisible()
  expect(await dialog.locator('.document-text').textContent()).toBe(fullDocument.text)
  await legend.getByRole('button', { name: 'Родительский пункт' }).click()
  await expect(dialog.locator('[data-context="parent"]')).toBeInViewport()
})

test('a second citation opens its own passage, not the first one', async ({ page }) => {
  await loadExample(page)
  const first = original.cases.find((item: { name: string }) => item.name === 'lease_answered').answer.sources[0]
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  await expect(page.getByRole('dialog').locator('mark')).toHaveText(targetPassage.text)
  await page.getByRole('button', { name: 'Закрыть документ' }).click()
  await page.getByRole('button', { name: 'Показать основание 1' }).click()
  await expect(page.getByRole('dialog').locator('mark')).toHaveText(first.quote)
  await page.getByRole('button', { name: 'Закрыть документ' }).click()
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  await expect(page.getByRole('dialog').locator('mark')).toHaveText(targetPassage.text)
})
