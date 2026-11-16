import { expect, test, type Locator, type Page } from '@playwright/test'
import { mkdirSync, readFileSync } from 'node:fs'
import { settleScroll } from './helpers/scroll'

// Synthetic long content exercises layout only; real corpus coverage is in test:stack.
const original = JSON.parse(readFileSync(new URL('../src/mocks/scenarios.json', import.meta.url), 'utf8'))

async function prepare(page: Page) {
  const data = structuredClone(original)
  const document = data.documents.find((d: { document_id: string }) => d.document_id === 'lease-a08-2024')
  const before = '😀 Раздел до основания. Исходные пробелы и переносы сохраняются.\r\n'.repeat(500)
  const first = 'Первое основание: условия первой части документа.\r\n'
  const second = 'Второе основание. Длинная цитата с условиями и исключениями.\r\n'.repeat(70)
  document.title = 'Длинное название исходного документа об условиях и исключениях. '.repeat(8)
  document.source_name = 'исходник_' + 'длинноеимя'.repeat(20) + '.txt'
  document.text = before + first + second + 'Приложение. Дополнительные положения документа.\r\n'.repeat(500)
  document.applicability = 'Условия из метаданных должны оставаться доступны с клавиатуры.\n'.repeat(80)
  const passages = [first, second].map((text, index) => ({
    passage_id: `long-${index}`, document_id: document.document_id, text,
    start: Array.from(before + (index ? first : '')).length,
    end: Array.from(before + (index ? first : '') + text).length,
    locator: `п. ${index + 1}` + (index ? ' Длинное обозначение исходного пункта.'.repeat(30) : ''),
  }))
  data.passages = passages
  data.cases[0].answer = { ...data.cases[0].answer,
    answer_text: 'Тестовый ответ с двумя основаниями.',
    claims: [{ text: 'Тестовый ответ с двумя основаниями.', passage_ids: passages.map(p => p.passage_id) }],
    sources: passages.map(p => ({ document_id: p.document_id, passage_id: p.passage_id, quote: p.text })),
  }
  await page.route(/\/src\/mocks\/scenarios\.json(?:\?.*)?$/, route => route.fulfill({
    contentType: 'application/javascript', body: `export default ${JSON.stringify(data)}`,
  }))
  await page.goto('/')
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Тестовый вопрос о длинном документе')
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).press('Enter')
  await expect(page.getByRole('article')).toBeVisible()
  return { document, passages }
}

async function focusedAndVisible(locator: Locator) {
  await expect(locator).toBeFocused()
  expect(await locator.evaluate(element => {
    const ring = element.matches('textarea') ? element.closest('.composer') ?? element : element
    const style = getComputedStyle(ring), bounds = element.getBoundingClientRect()
    return element.matches(':focus-visible') && style.outlineStyle !== 'none'
      && parseFloat(style.outlineWidth) >= 2 && bounds.width > 0 && bounds.height > 0
      && bounds.top >= -1 && bounds.bottom <= innerHeight + 1
  })).toBe(true)
}

async function expandMetadata(page: Page) {
  const metadata = page.getByRole('dialog').locator('.document-details')
  if (await metadata.getAttribute('open') === null) await metadata.locator('summary').first().press('Enter')
}

test('long inline quotation scrolls inside the chat while the draft and send control remain reachable', async ({ page }) => {
  await prepare(page)
  const main = page.getByRole('main'), input = page.getByRole('textbox', { name: 'Ваш юридический вопрос' })
  await expect(page.locator('.source-card blockquote')).toHaveCount(2)
  await input.fill('Сохранённый следующий вопрос')
  expect(await main.evaluate(e => e.scrollHeight > e.clientHeight)).toBe(true)
  await main.evaluate(e => { e.scrollTop = e.scrollHeight / 2 })
  const send = page.getByRole('button', { name: 'Отправить вопрос', exact: true })
  const box = await send.boundingBox()
  expect(box!.y).toBeGreaterThanOrEqual(0)
  expect(box!.y + box!.height).toBeLessThanOrEqual(page.viewportSize()!.height)
  expect(await send.evaluate(e => {
    const b = e.getBoundingClientRect()
    return e.contains(document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2))
  })).toBe(true)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth && scrollY === 0)).toBe(true)
  await input.focus()
  await input.press('Shift+Enter')
  await input.press('End')
  await input.pressSequentially('Вторая строка')
  await input.press('Tab')
  await focusedAndVisible(send)
  await send.press('Enter')
  await expect(page.locator('.user-message')).toHaveCount(2)
  await expect(page.locator('.user-message').last()).toContainText('Сохранённый следующий вопрос\nВторая строка')
})

test('long headings and metadata leave original text and close control available on a short phone screen', async ({ page }, info) => {
  const { document, passages } = await prepare(page)
  await page.setViewportSize({ width: 667, height: 375 })
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Черновик при повороте телефона')
  await page.getByRole('button', { name: 'Показать основание 2', exact: true }).click()
  await expandMetadata(page)
  const panel = page.getByRole('dialog'), scroll = panel.locator('.document-scroll')
  const close = panel.getByRole('button', { name: 'Закрыть документ' })
  expect((await scroll.boundingBox())!.height).toBeGreaterThanOrEqual(100)
  const bounds = await close.boundingBox()
  expect(bounds!.y).toBeGreaterThanOrEqual(0)
  expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(375)
  expect(bounds!.width).toBeGreaterThanOrEqual(40)
  expect(await panel.locator('pre').textContent()).toBe(document.text)
  await expect(panel.locator('.document-full-title')).toHaveText(document.title)
  await expect(panel.locator('.document-full-locator')).toHaveText('Выбранное основание: ' + passages[1].locator)
  await expect(panel.locator('mark')).toHaveText(passages[1].text)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  mkdirSync('../artifacts/frontend', { recursive: true })
  await page.screenshot({ path: `../artifacts/frontend/d3-d3-landscape-${info.project.name}.png` })
  await page.keyboard.press('Escape')
  await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toHaveValue('Черновик при повороте телефона')
  await expect(page.getByRole('button', { name: 'Показать основание 2', exact: true })).toBeFocused()
})

test('keyboard reaches date disclosures and both scroll regions and wraps within a modal', async ({ page }) => {
  await prepare(page)
  const trigger = page.getByRole('button', { name: 'Открыть документ основания 2', exact: true })
  await trigger.focus()
  await trigger.press('Enter')
  const panel = page.getByRole('dialog')
  const close = panel.getByRole('button', { name: 'Закрыть документ' })
  await focusedAndVisible(close)
  await page.keyboard.press('Tab')
  await focusedAndVisible(panel.locator('.document-details > summary'))
  if (await panel.locator('.document-details').getAttribute('open') === null) await page.keyboard.press('Space')
  await page.keyboard.press('Tab')
  await focusedAndVisible(panel.locator('.document-context'))
  await page.keyboard.press('Tab')
  const condition = panel.getByText('Условия применения из документа', { exact: true })
  await focusedAndVisible(condition)
  await page.keyboard.press('Enter')
  await expect(panel.locator('.document-applicability')).toHaveAttribute('open', '')
  const scroll = panel.locator('.document-scroll')
  for (let step = 0; step < 6 && !await scroll.evaluate(e => e === document.activeElement); step++) await page.keyboard.press('Tab')
  await focusedAndVisible(scroll)
  if (await panel.getAttribute('aria-modal') === 'true') {
    await page.keyboard.press('Tab')
    await focusedAndVisible(close)
    await page.keyboard.press('Shift+Tab')
    await focusedAndVisible(panel.locator('.document-scroll'))
  }
  await page.keyboard.press('Escape')
  await focusedAndVisible(trigger)
})

test('the entire long original can be read by keyboard without moving the chat or losing the selected quote', async ({ page }) => {
  const { document, passages } = await prepare(page)
  const main = page.getByRole('main')
  await page.getByRole('button', { name: 'Показать основание 2', exact: true }).click()
  const chatTop = await main.evaluate(e => e.scrollTop)
  const scroll = page.getByRole('dialog').locator('.document-scroll')
  await scroll.focus()
  await scroll.press('End')
  await expect.poll(() => scroll.evaluate(e => e.scrollTop + e.clientHeight >= e.scrollHeight - 2)).toBe(true)
  await settleScroll(scroll)
  await scroll.hover()
  await page.mouse.wheel(0, 1000)
  await settleScroll(scroll)
  expect(await main.evaluate(e => e.scrollTop)).toBe(chatTop)
  await scroll.press('Home')
  await expect.poll(() => scroll.evaluate(e => e.querySelector('pre')!.getBoundingClientRect().top >= e.getBoundingClientRect().top - 1)).toBe(true)
  await settleScroll(scroll)
  await expect(scroll).toBeFocused()
  await page.keyboard.press('PageDown')
  await expect.poll(() => scroll.evaluate(e => e.scrollTop)).toBeGreaterThan(0)
  expect(await main.evaluate(e => e.scrollTop)).toBe(chatTop)
  expect(await page.getByRole('dialog').locator('pre').textContent()).toBe(document.text)
  await expect(page.getByRole('dialog').locator('mark')).toHaveText(passages[1].text)
})

test('changing screen size preserves keyboard focus and reading position rather than jumping back to the quote', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await prepare(page)
  await page.getByRole('button', { name: 'Показать основание 2', exact: true }).click()
  const panel = page.getByRole('dialog'), scroll = panel.locator('.document-scroll')
  await scroll.focus()
  await scroll.press('End')
  await expect.poll(() => scroll.evaluate(e => e.scrollTop + e.clientHeight >= e.scrollHeight - 2)).toBe(true)
  await settleScroll(scroll)
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(panel).toHaveAttribute('aria-modal', 'true')
  await expect(scroll).toBeFocused()
  expect(await scroll.evaluate(e => e.scrollTop / (e.scrollHeight - e.clientHeight))).toBeGreaterThan(0.8)
  await page.setViewportSize({ width: 1440, height: 1000 })
  await expect(panel).toHaveAttribute('aria-modal', 'false')
  await expect(scroll).toBeFocused()
})

test('Tab keeps a visible focus on the composer and citations after returning from an original', async ({ page }, info) => {
  await prepare(page)
  const input = page.getByRole('textbox', { name: 'Ваш юридический вопрос' })
  await input.focus()
  await input.press('Tab')
  await page.keyboard.press('Shift+Tab')
  await focusedAndVisible(input)
  await page.getByRole('button', { name: 'Показать основание 1', exact: true }).press('Enter')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: 'Показать основание 1', exact: true })).toBeFocused()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  mkdirSync('../artifacts/frontend', { recursive: true })
  await page.screenshot({ path: `../artifacts/frontend/d3-d3-keyboard-${info.project.name}.png` })
})

test('a shrinking and panning visual viewport keeps the draft and send control above a software keyboard', async ({ page }, info) => {
  // Emulates browser viewport events, not a physical iOS/Android keyboard.
  await page.addInitScript(() => {
    const viewport = Object.assign(new EventTarget(), { height: innerHeight, offsetTop: 0, scale: 1 })
    Object.defineProperty(window, 'visualViewport', { value: viewport, configurable: true })
  })
  await prepare(page)
  const input = page.getByRole('textbox', { name: 'Ваш юридический вопрос' }), shell = page.locator('.app-shell')
  await input.fill('Черновик при открытой клавиатуре')
  await expect(page.getByRole('button', { name: 'Отправить вопрос', exact: true })).toBeEnabled()
  await page.evaluate(() => {
    Object.assign(visualViewport!, { height: 350, offsetTop: 45 })
    visualViewport!.dispatchEvent(new Event('resize'))
  })
  await expect.poll(async () => (await shell.boundingBox())!.height).toBe(350)
  const bounds = await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).boundingBox()
  expect(bounds!.y).toBeGreaterThanOrEqual(45)
  expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(395)
  expect((await page.getByRole('main').boundingBox())!.height).toBeGreaterThan(24)
  await expect(input).toHaveValue('Черновик при открытой клавиатуре')
  await expect(page.getByRole('button', { name: 'Отправить вопрос', exact: true })).toBeEnabled()
  mkdirSync('../artifacts/frontend', { recursive: true })
  await page.screenshot({ path: `../artifacts/frontend/d3-d3-viewport-${info.project.name}.png`, animations: 'disabled' })
  await page.evaluate(() => {
    Object.assign(visualViewport!, { height: innerHeight, offsetTop: 0 })
    visualViewport!.dispatchEvent(new Event('resize'))
  })
  await expect.poll(async () => (await shell.boundingBox())!.height).toBe(page.viewportSize()!.height)
  await page.evaluate(() => {
    Object.assign(visualViewport!, { height: innerHeight / 2, offsetTop: 100, scale: 2 })
    visualViewport!.dispatchEvent(new Event('resize'))
  })
  await expect.poll(async () => (await shell.boundingBox())!.height).toBe(page.viewportSize()!.height)
  expect((await shell.boundingBox())!.y).toBe(0)
})
