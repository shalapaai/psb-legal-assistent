import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  timeout: 20_000,
  fullyParallel: true,
  workers: 2,
  reporter: 'list',
  use: { trace: 'retain-on-failure' },
  projects: [
    { name: 'contracts', testMatch: ['api-contract.spec.ts', 'source-contract.spec.ts', 'source-context.spec.ts', 'quote-context.spec.ts', 'copy-answer.spec.ts'] },
    { name: 'desktop', testMatch: ['chat.spec.ts', 'document-viewer.spec.ts'], use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 1000 }, baseURL: 'http://127.0.0.1:5187' } },
    { name: 'mobile', testMatch: ['chat.spec.ts', 'document-viewer.spec.ts'], use: { ...devices['Desktop Chrome'], viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, baseURL: 'http://127.0.0.1:5187' } },
    { name: 'live', testMatch: ['live.spec.ts', 'dialogue.spec.ts', 'library.spec.ts', 'composer.spec.ts'], use: { ...devices['Desktop Chrome'], baseURL: 'http://127.0.0.1:5189' } },
    { name: 'dialogue-mobile', testMatch: 'dialogue.spec.ts', use: { ...devices['Desktop Chrome'], viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, baseURL: 'http://127.0.0.1:5189' } },
    { name: 'sources-desktop', testMatch: ['source-api.spec.ts', 'source-applicability.spec.ts'], use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 1000 }, baseURL: 'http://127.0.0.1:5189' } },
    { name: 'sources-mobile', testMatch: ['source-api.spec.ts', 'source-applicability.spec.ts'], use: { ...devices['Desktop Chrome'], viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, baseURL: 'http://127.0.0.1:5189' } },
    { name: 'unconfigured', testMatch: 'unconfigured.spec.ts', use: { ...devices['Desktop Chrome'], baseURL: 'http://127.0.0.1:5188' } },
    ...[
      { name: 'ui-phone', viewport: { width: 320, height: 568 }, isMobile: true, hasTouch: true },
      { name: 'ui-tablet', viewport: { width: 768, height: 1024 }, isMobile: true, hasTouch: true },
      { name: 'ui-desktop', viewport: { width: 1440, height: 1000 }, isMobile: false, hasTouch: false },
    ].map(profile => ({ name: profile.name, testMatch: 'usability.spec.ts', use: {
      ...devices['Desktop Chrome'], ...profile, baseURL: 'http://127.0.0.1:5187',
    } })),
  ],
  webServer: [
    { command: 'npm run dev -- --port 5189', url: 'http://127.0.0.1:5189', reuseExistingServer: false, env: { VITE_API_MODE: 'live' } },
    { command: 'npm run dev -- --port 5187', url: 'http://127.0.0.1:5187', reuseExistingServer: false, env: { VITE_API_MODE: 'fixtures' } },
    { command: 'npm run dev -- --port 5188', url: 'http://127.0.0.1:5188', reuseExistingServer: false, env: { VITE_API_MODE: 'unconfigured' } },
  ],
})
