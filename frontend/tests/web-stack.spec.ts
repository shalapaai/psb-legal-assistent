import { expect, test, type Page } from '@playwright/test'
import { mkdir } from 'node:fs/promises'
import type { Answer, Query } from '../src/shared/contracts'

async function ask(page: Page, question: string): Promise<Answer> {
  const response = page.waitForResponse(r => r.url().endsWith('/api/questions') && r.request().method() === 'POST')
  await page.getByRole('textbox').fill(question)
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  return (await response).json()
}

test('real engine: clarification → selected contract → original → chat → failure → retry', async ({ page, request }, info) => {
  const provider = await (await request.get('/_test/provider')).json()
  expect(provider.synthetic).toBe(true)
  const health = await (await request.get('/api/health')).json()
  expect(health.answer_service_configured).toBe(true)
  expect(health.documents).toBe(21)
  const errors: string[] = [], queries: Query[] = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('request', r => {
    if (r.url().endsWith('/api/questions') && r.method() === 'POST') queries.push(r.postDataJSON())
  })
  // No route.fulfill/continue: all browser responses and requests use real HTTP.
  await page.goto('/')
  await expect(page.getByRole('navigation', { name: 'Примеры ответов' })).toHaveCount(0)
  const clarification = await ask(page, 'Какие условия договора с Альфой?')
  expect(clarification.status).toBe('clarification')
  expect(clarification.sources).toEqual([])
  await expect(page.locator('.clarification-question')).toContainText('П-17/2024')
  expect((await (await request.get('/_test/provider')).json()).calls).toBe(provider.calls)

  const answer = await ask(page, 'Договор П-17/2024. Какие условия поставки?')
  expect(answer.status).toBe('answered')
  expect((await (await request.get('/_test/provider')).json()).calls).toBe(provider.calls + 2)
  expect(queries[1].history.map(m => m.role)).toEqual(['user', 'assistant'])
  expect(queries[1].history[0].content).toBe(queries[0].question)
  const source = answer.sources[0]
  const document = await (await request.get('/api/documents/' + source.document_id)).json()
  const passage = await (await request.get('/api/passages/' + source.passage_id)).json()
  expect(document.title).toContain('П-17/2024')
  expect(Array.from(document.text).slice(passage.start, passage.end).join('')).toBe(passage.text)
  expect(passage.text).toContain(source.quote)
  await page.getByRole('textbox').fill('Сохранённый черновик')
  const trigger = page.getByRole('button', { name: 'Показать основание 1', exact: true })
  await trigger.click()
  const panel = page.getByRole('dialog')
  await expect(panel).toBeVisible()
  expect(await panel.locator('pre').textContent()).toBe(document.text)
  await expect(panel.locator('mark')).toHaveText(source.quote)
  const mark = await panel.locator('mark').boundingBox()
  const scroll = await panel.locator('.document-scroll').boundingBox()
  expect(mark!.y).toBeGreaterThanOrEqual(scroll!.y - 1)
  expect(mark!.y + mark!.height).toBeLessThanOrEqual(scroll!.y + scroll!.height + 1)
  if (info.project.name.endsWith('mobile')) await expect(panel).toHaveAttribute('aria-modal', 'true')
  await mkdir('../artifacts/frontend', { recursive: true })
  // Visible label prevents a synthetic-provider screenshot becoming a live-model claim.
  await page.evaluate(() => {
    const label = document.createElement('div')
    label.textContent = 'D2-D3: тестовый провайдер LLM; настоящий API, движок и корпус'
    label.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:99999;background:#fff3cd;color:#000;padding:6px;font:12px sans-serif'
    label.id = 'synthetic-test-label'; document.querySelector('dialog')!.append(label)
  })
  await expect(page.locator('#synthetic-test-label')).toBeVisible()
  await page.screenshot({ path: `../artifacts/frontend/d2-d3-${info.project.name}.png` })
  await page.evaluate(() => document.getElementById('synthetic-test-label')?.remove())
  await page.getByRole('button', { name: 'Закрыть документ' }).click()
  await expect(panel).not.toBeVisible()
  await expect(trigger).toBeFocused()
  await expect(page.getByRole('textbox')).toHaveValue('Сохранённый черновик')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)

  await request.post('/_test/fail-next')
  const failed = await ask(page, 'Какие условия поставки по П-17/2024?')
  expect(failed.status).toBe('technical_error')
  const last = page.getByRole('article').last()
  await expect(last.getByRole('heading', { name: 'Не удалось получить ответ' })).toBeVisible()
  await expect(last.locator('.sources')).toHaveCount(0)
  const retry = page.waitForResponse(r => r.url().endsWith('/api/questions') && r.request().method() === 'POST')
  await page.getByRole('button', { name: 'Повторить вопрос' }).click()
  expect((await (await retry).json()).status).toBe('answered')
  await expect(last.locator('.sources')).toBeVisible()
  expect(queries[3]).toEqual(queries[2])
  await expect(page.locator('.user-message')).toHaveCount(3)
  await page.getByRole('button', { name: 'Новый диалог' }).click()
  const independent = await ask(page, 'Какая арендная плата по А-08/2024?')
  expect(independent.status).toBe('answered')
  const lease = await (await request.get('/api/documents/' + independent.sources[0].document_id)).json()
  expect(lease.title).toContain('А-08/2024')
  expect(queries[4].history).toEqual([])
  await expect(page.getByRole('article')).toHaveCount(1)
  expect((await (await request.get('/_test/provider')).json()).calls).toBeGreaterThan(provider.calls)
  expect(errors).toEqual([])
})
