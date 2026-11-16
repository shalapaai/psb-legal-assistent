import { test } from '@playwright/test'

export function serviceReady() {
  test.beforeEach(async ({ page }) => {
    await page.route('**/api/health', route => route.fulfill({
      json: { status: 'ready', answer_service_configured: true } }))
  })
}
