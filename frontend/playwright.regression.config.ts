import { defineConfig, devices } from '@playwright/test';

// Self-contained UI regressions: every API response is a fixture, no live fleet or credentials.
export default defineConfig({
  testDir: './tests/regressions',
  outputDir: '../release/regression-results',
  fullyParallel: false,
  workers: 1,
  timeout: 60_000,
  // the development server compiles a page at its first visit: on a busy machine that takes longer than the default 5 s
  expect: { timeout: 15_000 },
  reporter: 'list',
  use: { ...devices['Desktop Chrome'], baseURL: 'http://127.0.0.1:3107', trace: 'retain-on-failure', actionTimeout: 10_000 },
  webServer: {
    command: 'npm run dev -- --hostname 127.0.0.1 --port 3107',
    url: 'http://127.0.0.1:3107/login',
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
    // a LAN name for the plain-HTTP copy test (mapped to 127.0.0.1 in its browser)
    env: { OCTOFLEET_DEV_ORIGINS: 'srv-01.example.com' },
  },
});
