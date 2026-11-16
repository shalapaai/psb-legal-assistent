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
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Сохранённый черновик')
  const trigger = page.getByRole('button', { name: 'Показать основание 2' })
  await trigger.click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  expect(await dialog.locator('.document-text').textContent()).toBe(fullDocument.text)
  await expect(dialog.locator('mark')).toHaveText(targetPassage.text)
  await expect(dialog.locator('.document-full-locator')).toContainText('п. 3.2')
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
  await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toHaveValue('Сохранённый черновик')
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
  await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toBeVisible()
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

test('document left edge resizes the panel within chat layout limits', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'desktop', 'Side panel is desktop only')
  await loadExample(page)
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  const panel = page.getByRole('dialog')
  const handle = page.getByRole('separator', { name: 'Изменить ширину документа' })
  const before = (await panel.boundingBox())!
  const edge = (await handle.boundingBox())!
  await page.mouse.move(edge.x + 3, edge.y + 150)
  await page.mouse.down()
  await page.mouse.move(edge.x - 117, edge.y + 150, { steps: 8 })
  await page.mouse.up()
  await expect.poll(async () => Math.round((await panel.boundingBox())!.width)).toBe(Math.round(before.width + 120))
  await handle.focus()
  await page.keyboard.press('Home')
  await expect.poll(async () => Math.round((await panel.boundingBox())!.width)).toBe(400)
  await page.keyboard.press('End')
  await expect.poll(async () => Math.round((await panel.boundingBox())!.width)).toBe(860)
  expect((await page.locator('.workspace').boundingBox())!.width).toBeGreaterThanOrEqual(360)
  expect(await panel.locator('.document-text').textContent()).toBe(fullDocument.text)
})

test('date details and document share a draggable horizontal divider', async ({ page }) => {
  await loadExample(page)
  await page.getByRole('button', { name: 'Показать основание 2' }).click()
  const panel = page.getByRole('dialog')
  const details = panel.locator('.document-details')
  const handle = page.getByRole('separator', { name: 'Изменить высоту сведений о дате' })
  await expect(handle).toHaveCount(0)
  await details.locator(':scope > summary').click()
  await expect(handle).toBeVisible()
  const context = panel.getByRole('region', { name: 'Сведения о документе' })
  const text = panel.locator('.document-scroll')
  const before = (await context.boundingBox())!.height
  const textBefore = (await text.boundingBox())!.height
  const edge = (await handle.boundingBox())!
  await page.mouse.move(edge.x + edge.width / 2, edge.y + 5)
  await page.mouse.down()
  await page.mouse.move(edge.x + edge.width / 2, edge.y + 65, { steps: 6 })
  await page.mouse.up()
  await expect.poll(async () => Math.round((await context.boundingBox())!.height)).toBe(Math.round(before + 60))
  expect((await text.boundingBox())!.height).toBeCloseTo(textBefore - 60, 0)
  await handle.focus()
  await page.keyboard.press('Home')
  await expect.poll(async () => Math.round((await context.boundingBox())!.height)).toBe(48)
  await page.keyboard.press('End')
  expect((await text.boundingBox())!.height).toBeGreaterThanOrEqual(100)
  await details.locator(':scope > summary').click()
  await expect(handle).toHaveCount(0)
})

test('saved chats survive reload and can be switched and deleted', async ({ page }) => {
  await loadExample(page)
  const first = await page.locator('.user-message').innerText()
  await page.getByRole('button', { name: 'Новый диалог', exact: true }).click()
  await expect(page.getByRole('article')).toHaveCount(0)
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Второй отдельный вопрос')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('article')).toHaveCount(1)
  await page.reload()
  await expect(page.locator('.user-message')).toHaveText('Второй отдельный вопрос')
  await expect(page.getByRole('article')).toHaveCount(1)
  const history = page.getByRole('navigation', { name: 'История чатов' })
  await expect(history.locator('.chat-history-item')).toHaveCount(2)
  await history.getByRole('button', { name: first, exact: true }).click()
  await expect(page.locator('.user-message')).toHaveText(first)
  await expect(page.getByRole('article')).toHaveCount(1)
  await history.getByRole('button', { name: `Удалить чат: ${first}`, exact: true }).click()
  await expect(page.locator('.user-message')).toHaveText('Второй отдельный вопрос')
  await page.reload()
  await expect(history.locator('.chat-history-item')).toHaveCount(1)
})

test('switching chats cancels the in-flight answer without leaking it', async ({ page }) => {
  await loadExample(page)
  const first = await page.locator('.user-message').innerText()
  await page.getByRole('button', { name: 'Новый диалог', exact: true }).click()
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Вопрос с отменённым ожиданием')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  const history = page.getByRole('navigation', { name: 'История чатов' })
  await history.getByRole('button', { name: first, exact: true }).click()
  await expect(page.locator('.user-message')).toHaveText(first)
  await history.getByRole('button', { name: 'Вопрос с отменённым ожиданием', exact: true }).click()
  await expect(page.getByText('Ожидание отменено. Вопрос сохранён.', { exact: false })).toBeVisible()
  await expect(page.getByRole('article')).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('button', { name: 'Повторить вопрос', exact: true })).toBeVisible()
  await expect(page.getByRole('article')).toHaveCount(0)
})

test('unavailable browser storage leaves chat usable and reports saving failure', async ({ page }) => {
  await page.addInitScript(() => { Storage.prototype.setItem = () => { throw new Error('Storage disabled') } })
  await loadExample(page)
  await expect(page.getByText('Не удалось сохранить историю в браузере.', { exact: false })).toBeVisible()
  await expect(page.getByRole('article')).toHaveCount(1)
})
