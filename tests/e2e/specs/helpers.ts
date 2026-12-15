import { Page, test, type APIResponse, type Route } from '@playwright/test';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';

export const API_URL = process.env.API_URL || 'http://localhost:8080';
const API_KEY = process.env.TEST_API_KEY || 'a9544b6300030bda29268e0f207b88ba446f6a31669a7c63';

export async function login(page: Page) {
  const password = process.env.TEST_PASSWORD || 'admin';
  await page.goto('/login');
  await page.waitForTimeout(1000);
  await page.locator('input[type="text"], input[name="username"]').first().fill('admin');
  await page.locator('input[type="password"], input[name="password"]').first().fill(password);
  await page.click('button:has-text("Sign In"), button:has-text("Anmelden"), button[type="submit"]');
  await page.waitForURL('**/', { timeout: 10000 });
}

let adminToken: Promise<string> | undefined;

/** Login token of the admin (TEST_PASSWORD), fetched once per worker. */
function getAdminToken(): Promise<string> {
  adminToken ??= (async () => {
    const res = await fetch(`${API_URL}/api/v1/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'admin', password: process.env.TEST_PASSWORD || 'admin' }),
    });
    if (!res.ok) throw new Error(`admin login failed: ${res.status}`);
    return (await res.json()).access_token;
  })();
  return adminToken;
}

/**
 * Headers for API calls in tests. Routes that read or change fleet data, jobs or users need a
 * user account, so this sends the admin's token; the agent key stays for agent routes.
 */
export async function getAuthHeaders(): Promise<Record<string, string>> {
  return {
    'X-API-Key': API_KEY,
    Authorization: `Bearer ${await getAdminToken()}`,
  };
}

/**
 * The real answer of a routed request and its JSON, for a route that changes it; null when the page
 * dropped the request meanwhile (a reload or a newer request of the same view cancelled it): Playwright
 * then disposes the answer ("Response has been disposed") and there is nothing left to fulfil.
 */
export async function fetchRouted(route: Route): Promise<{ response: APIResponse; json: any } | null> {
  try {
    const response = await route.fetch();
    return { response, json: await response.json() };
  } catch (error) {
    if (/has been disposed|has been closed/.test(String(error))) return null;
    throw error;
  }
}

/** With two or more workers: the tests of every spec that calls runAlone(name) with the same name never run at the same
 *  time - for a spec that switches a fleet-wide setting (Settings -> Failover clusters Off) and the specs whose pages
 *  it changes. Each test holds a lock file in the runner's temp folder (one runner per stack); the time spent waiting
 *  for it is added to the test's timeout. A lock older than 3 minutes (a worker that died) is taken over. */
export function runAlone(name: string) {
  const file = path.join(os.tmpdir(), `octofleet-e2e-${name}.lock`);
  let held = false;
  test.beforeEach(async ({}, testInfo) => {
    const start = Date.now();
    for (;;) {
      try {
        fs.writeFileSync(file, `${process.pid} ${testInfo.title}`, { flag: 'wx' });
        break;
      } catch (e) {
        if ((e as NodeJS.ErrnoException).code !== 'EEXIST') throw e;
        try {
          if (Date.now() - fs.statSync(file).mtimeMs > 180_000) fs.unlinkSync(file);
        } catch { /* released meanwhile */ }
        await new Promise((r) => setTimeout(r, 250));
      }
    }
    held = true;
    testInfo.setTimeout(testInfo.timeout + (Date.now() - start));
  });
  test.afterEach(async () => {
    if (held) fs.rmSync(file, { force: true });
    held = false;
  });
}
