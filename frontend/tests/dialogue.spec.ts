import { expect, test, type Page } from '@playwright/test'
import { serviceReady } from './helpers/service'
import { readFileSync } from 'node:fs'
import type { Answer, Query } from '../src/shared/contracts'

// HTTP-contract tests: these prepared responses do not evaluate a real LLM.
const fixtures = JSON.parse(readFileSync(new URL('../src/mocks/scenarios.json', import.meta.url), 'utf8'))
const example = fixtures.cases[0]

function answered(query: Query): Answer {
  return { ...structuredClone(example.answer), request_id: query.request_id }
}

function clarification(query: Query, question = 'Уточните номер договора.'): Answer {
  return { request_id: query.request_id, status: 'clarification', answer_text: question,
    claims: [], sources: [], missing_information: ['Номер договора.'],
    clarification_question: question, reason: null }
}

function partial(query: Query, question: string | null): Answer {
  const result = answered(query)
  return { ...result, status: 'partial', missing_information: ['Дата события.'],
    clarification_question: question,
    answer_text: result.answer_text + '\nДля полного ответа нужна дата события.' }
}

async function sources(page: Page) {
  await page.route('**/api/source-context', route => route.fulfill({ status: 503, body: '' }))
  await page.route('**/api/documents/*', route => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop()!)
    return route.fulfill({ json: fixtures.documents.find((d: { document_id: string }) => d.document_id === id) })
  })
  await page.route('**/api/passages/*', route => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop()!)
    return route.fulfill({ json: fixtures.passages.find((p: { passage_id: string }) => p.passage_id === id) })
  })
}

async function ask(page: Page, text: string) {
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill(text)
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
}

test('successive clarifications keep the original question and do not overwrite the draft', async ({ page }) => {
  const queries: Query[] = [], answers: Answer[] = []
  await page.route('**/api/questions', route => {
    const query: Query = route.request().postDataJSON()
    queries.push(query)
    const answer = queries.length === 1 ? clarification(query)
      : queries.length === 2 ? clarification(query, 'Уточните дату события.') : answered(query)
    answers.push(answer)
    return route.fulfill({ json: answer })
  })
  await sources(page)
  await page.goto('/')
  await ask(page, 'Какой порядок оплаты по договору?')
  await expect(page.locator('.follow-up')).toContainText('Предыдущие реплики сохранятся')
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Договор А-08/2024')
  await page.getByRole('button', { name: 'Уточнить обстоятельства', exact: true }).click()
  await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toBeFocused()
  await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toHaveValue('Договор А-08/2024')
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).press('Enter')
  await expect(page.locator('.clarification-question').last()).toHaveText('Уточните дату события.')
  await expect(page.locator('.follow-up')).toHaveCount(1)
  await ask(page, 'Август 2024 года')
  await expect(page.getByRole('article')).toHaveCount(3)
  await expect(page.getByRole('article').last()).toHaveClass(/answer-answered/)
  expect(queries[2].question).toBe('Август 2024 года')
  expect(queries[2].history).toEqual([
    { role: 'user', content: queries[0].question }, { role: 'assistant', content: answers[0].answer_text },
    { role: 'user', content: queries[1].question }, { role: 'assistant', content: answers[1].answer_text },
  ])
  expect(new Set(queries.map(query => query.request_id)).size).toBe(3)
  await expect(page.locator('.follow-up')).toHaveCount(0)
})

for (const question of [null, 'На какую дату нужно проверить условия?']) {
  test(`partial response with ${question ? 'a question' : 'missing information only'} offers a working continuation`, async ({ page }) => {
    const queries: Query[] = [], answers: Answer[] = []
    await page.route('**/api/questions', route => {
      const query: Query = route.request().postDataJSON()
      queries.push(query)
      const answer = queries.length === 1 ? partial(query, question) : answered(query)
      answers.push(answer)
      return route.fulfill({ json: answer })
    })
    await sources(page)
    await page.goto('/')
    await ask(page, 'Расскажите об условиях аренды.')
    const first = page.getByRole('article').first()
    await expect(first.locator('.claim')).toHaveCount(example.answer.claims.length)
    await expect(first.locator('.sources')).toBeVisible()
    await expect(first.locator('.gap')).toContainText('Дата события.')
    await expect(first.locator('.follow-up')).toContainText('Как дополнить ответ')
    await expect(first.getByRole('button', { name: /документ/i })).toHaveCount(example.answer.sources.length)
    await expect(first.getByRole('button', { name: 'Предоставить недостающий документ' })).toHaveCount(0)
    await page.getByRole('button', { name: 'Уточнить обстоятельства', exact: true }).click()
    await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toBeFocused()
    await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toHaveAttribute('placeholder', /Уточните обстоятельства/)
    await ask(page, 'На 1 августа 2024 года.')
    await expect(page.getByRole('article').last()).toHaveClass(/answer-answered/)
    expect(queries[1].history).toEqual([
      { role: 'user', content: queries[0].question },
      { role: 'assistant', content: answers[0].answer_text },
    ])
    await expect(first.locator('.claim')).toHaveCount(example.answer.claims.length)
    await expect(first.locator('.sources')).toBeVisible()
  })
}

test('failure and retry preserve the clarification, original Query and a typed next draft', async ({ page }) => {
  const queries: Query[] = []
  await page.route('**/api/questions', route => {
    const query: Query = route.request().postDataJSON()
    queries.push(query)
    if (queries.length === 2) return route.fulfill({ status: 503, json: { detail: 'private-error' } })
    return route.fulfill({ json: queries.length === 1 ? clarification(query) : answered(query) })
  })
  await sources(page)
  await page.goto('/')
  await ask(page, 'Какие условия аренды?')
  await expect(page.locator('.clarification-question')).toBeVisible()
  await ask(page, 'Договор А-08/2024')
  await expect(page.getByRole('article').last()).toHaveClass(/answer-technical_error/)
  await expect(page.getByRole('article')).toHaveCount(2)
  await expect(page.locator('.clarification-question')).toBeVisible()
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Следующий вопрос пока в черновике')
  await page.getByRole('button', { name: 'Повторить вопрос', exact: true }).click()
  await expect(page.getByRole('article').last()).toHaveClass(/answer-answered/)
  expect(queries[2]).toEqual(queries[1])
  await expect(page.locator('.user-message')).toHaveCount(2)
  await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toHaveValue('Следующий вопрос пока в черновике')
  await ask(page, 'А когда платить?')
  await expect(page.getByRole('article')).toHaveCount(3)
  expect(queries[3].history.map(message => message.content)).not.toContain('private-error')
  expect(queries[3].history.map(message => message.role)).toEqual(['user', 'assistant', 'user', 'assistant'])
})

for (const outcome of ['failed', 'cancelled']) {
  test(`a ${outcome} old turn cannot be retried after the conversation continues`, async ({ page }) => {
    const queries: Query[] = []
    let release!: () => void
    const held = new Promise<void>(resolve => { release = resolve })
    await page.route('**/api/questions', async route => {
      const query: Query = route.request().postDataJSON()
      queries.push(query)
      if (queries.length === 1) {
        if (outcome === 'cancelled') await held
        await route.fulfill({ status: 503, json: { detail: 'private-error' } }).catch(() => {})
      } else await route.fulfill({ json: answered(query) })
    })
    await sources(page)
    await page.goto('/')
    await ask(page, 'Незавершённый вопрос')
    if (outcome === 'cancelled') {
      await expect.poll(() => queries.length).toBe(1)
      await page.getByRole('button', { name: 'Отменить', exact: true }).click()
      release()
    }
    await expect(page.getByRole('button', { name: 'Повторить вопрос', exact: true })).toBeVisible()
    await ask(page, 'Новый вопрос по аренде')
    await expect(page.getByRole('article').last()).toHaveClass(/answer-answered/)
    await expect(page.getByRole('button', { name: 'Повторить вопрос', exact: true })).toHaveCount(0)
    await expect(page.locator('.user-message')).toHaveCount(2)
    expect(queries[1].history).toEqual([])
    expect(queries).toHaveLength(2)
  })
}

test('reset during a retry rejects its late answer and starts a new clarification with empty history', async ({ page }) => {
  const queries: Query[] = []
  let release!: () => void
  const held = new Promise<void>(resolve => { release = resolve })
  await page.route('**/api/questions', async route => {
    const query: Query = route.request().postDataJSON()
    queries.push(query)
    if (queries.length === 1) return route.fulfill({ status: 503, json: { detail: 'private-error' } })
    if (queries.length === 2) {
      await held
      await route.fulfill({ json: answered(query) }).catch(() => {})
    } else await route.fulfill({ json: clarification(query, 'Уточните договор для нового вопроса.') })
  })
  await sources(page)
  await page.goto('/')
  await ask(page, 'Старый вопрос о контрагенте')
  await expect(page.getByRole('button', { name: 'Повторить вопрос', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Повторить вопрос', exact: true }).click()
  await expect.poll(() => queries.length).toBe(2)
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Старый черновик')
  await page.getByRole('button', { name: 'Новый диалог', exact: true }).click()
  await expect(page.getByRole('textbox', { name: 'Ваш юридический вопрос' })).toHaveValue('')
  release()
  await ask(page, 'Новый независимый вопрос')
  await expect(page.locator('.clarification-question')).toHaveText('Уточните договор для нового вопроса.')
  await expect(page.getByRole('article')).toHaveCount(1)
  await expect(page.locator('.user-message')).toHaveCount(1)
  await expect(page.locator('.user-message')).toContainText('Новый независимый вопрос')
  expect(queries[2].history).toEqual([])
  expect(queries[2].document_ids).toEqual([])
  expect(queries[2].request_id).not.toBe(queries[1].request_id)
})

serviceReady()
