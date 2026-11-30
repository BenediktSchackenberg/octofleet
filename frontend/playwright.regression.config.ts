import { defineConfig, devices } from '@playwright/test';

// Self-contained UI regressions: every API response is a fixture, no live fleet or credentials.
export default defineConfig({
  testDir: './tests/regressions',
  outputDir: '../release/regression-results',
  fullyParallel: false,
  workers: 1,
  timeout: 60_000,
  reporter: 'list',
  use: { ...devices['Desktop Chrome'], baseURL: 'http://127.0.0.1:3107', trace: 'retain-on-failure', actionTimeout: 10_000 },
  webServer: {
    command: 'npm run dev -- --hostname 127.0.0.1 --port 3107',
    url: 'http://127.0.0.1:3107/login',
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
  },
});
