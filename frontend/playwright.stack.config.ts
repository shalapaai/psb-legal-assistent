import { defineConfig, devices } from '@playwright/test'

// Separate from fixture/HTTP-contract suites: launches real Python HTTP API,
// retrieval, generation, validation and source registry. Only the LLM is synthetic.
export default defineConfig({
  testDir: './tests',
  testMatch: 'web-stack.spec.ts',
  outputDir: 'test-results-stack',
  timeout: 30_000,
  workers: 1,
  reporter: 'list',
  use: { baseURL: 'http://127.0.0.1:5190', trace: 'retain-on-failure' },
  projects: [
    { name: 'stack-desktop', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 1000 } } },
    { name: 'stack-mobile', use: { ...devices['Desktop Chrome'], viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true } },
  ],
  webServer: {
    command: 'cd .. && .venv/bin/python -m tests.web_demo_server',
    url: 'http://127.0.0.1:5190/api/health',
    reuseExistingServer: false,
  },
})
