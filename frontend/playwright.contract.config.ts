import { defineConfig } from '@playwright/test'

// These tests import the transport/parser directly: no API, Vite, browser or keys.
export default defineConfig({
  testDir: './tests', testMatch: ['api-contract.spec.ts', 'source-contract.spec.ts', 'source-context.spec.ts', 'quote-context.spec.ts', 'copy-answer.spec.ts'],
  timeout: 10_000, workers: 1, fullyParallel: false, reporter: 'list',
})
