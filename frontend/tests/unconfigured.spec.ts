import { expect, test } from '@playwright/test'

test('disabled fixtures never become an automatic fallback', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByText('Сервис ответов ещё не подключён. Демонстрационные ответы отключены.')).toBeVisible()
  await page.getByRole('textbox', { name: 'Ваш юридический вопрос' }).fill('Любой вопрос')
  await page.getByRole('button', { name: 'Отправить вопрос', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Не удалось получить ответ' })).toBeVisible()
  await expect(page.getByText('450 000', { exact: false })).toHaveCount(0)
  await expect(page.locator('.sources')).toHaveCount(0)
})
