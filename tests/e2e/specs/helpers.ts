import { Page, test, type APIRequestContext, type APIResponse, type Route } from '@playwright/test';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { randomUUID } from 'crypto';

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
 *  for it is added to the test's timeout. A stale lock is taken over only after its worker has exited. */
export function runAlone(name: string) {
  const file = path.join(os.tmpdir(), `octofleet-e2e-${name}.lock`);
  let owner: string | null = null;
  let heartbeat: NodeJS.Timeout | null = null;
  test.beforeEach(async ({}, testInfo) => {
    const start = Date.now();
    const originalTimeout = testInfo.timeout;
    const identity = `${process.pid} ${randomUUID()}`;
    for (;;) {
      const waited = Date.now() - start;
      if (waited > 300_000) throw new Error(`Timed out waiting for E2E lock ${name}`);
      // beforeEach is part of the 30-second test timeout: extend it while waiting, not after acquisition.
      testInfo.setTimeout(originalTimeout + waited + 1_000);
      try {
        fs.writeFileSync(file, identity, { flag: 'wx' });
        owner = identity;
        heartbeat = setInterval(() => {
          try {
            if (fs.readFileSync(file, 'utf8') === identity) fs.utimesSync(file, new Date(), new Date());
          } catch { /* lock was released or taken over */ }
        }, 10_000);
        heartbeat.unref();
        break;
      } catch (e) {
        if ((e as NodeJS.ErrnoException).code !== 'EEXIST') throw e;
        try {
          if (Date.now() - fs.statSync(file).mtimeMs > 180_000) {
            const pid = Number(fs.readFileSync(file, 'utf8').split(' ')[0]);
            let alive = false;
            if (Number.isInteger(pid) && pid > 0) {
              try { process.kill(pid, 0); alive = true; }
              catch (error) { alive = (error as NodeJS.ErrnoException).code !== 'ESRCH'; }
            }
            if (!alive) fs.unlinkSync(file);
          }
        } catch { /* released meanwhile */ }
        await new Promise((r) => setTimeout(r, 250));
      }
    }
    testInfo.setTimeout(originalTimeout + (Date.now() - start));
  });
  test.afterEach(async () => {
    if (heartbeat) clearInterval(heartbeat);
    heartbeat = null;
    try {
      if (owner && fs.readFileSync(file, 'utf8') === owner) fs.unlinkSync(file);
    } catch { /* already released */ }
    owner = null;
  });
}

// C8-14 (crun round 8): the gate holds every install of a cluster whose state is not known or not healthy, so a spec that
// tests the maintenance window or "Install now" gives its fixture cluster a healthy read - every node Up and, with S2D,
// storage healthy - in the shape the agents send (as tests/api/test_cluster_maintenance_window.py healthy_inventory)
export function healthyClusterInventory(name: string, nodes: string[], s2d = true, id?: string) {
  const parts: Record<string, unknown> = {
    nodes: { ok: true, items: nodes.map((n) => ({ name: n, state: 0, stateName: 'Up', drain: 0 })) },
  };
  if (s2d) {
    parts.virtualDisks = { ok: true, items: [{ name: 'Volume1', health: 0, healthName: 'Healthy', operationalStatus: ['OK'], statusCodes: [2] }] };
    parts.disks = { ok: true, items: nodes.map((n) => ({ name: n, total: 4, healthy: 4, warning: 0, unhealthy: 0, unknownHealth: 0, maintenance: 0, disks: [] })) };
    parts.jobs = { ok: true, items: [] };
    // C8-8 (crun round 9): the S2D Health Service's group as the lab read it (GroupType 123, its resources Online)
    parts.roles = { ok: true, items: [{ name: 'SDDC Group', type: 123, typeName: 'Core SDDC', isCore: true, state: 0, stateName: 'Online',
      ownerNode: nodes[0], resources: [
        { name: 'Cluster Virtual Disk (ClusterPerformanceHistory)', type: 'Physical Disk', state: 2, stateName: 'Online' },
        { name: 'Health', type: 'Health Service', state: 2, stateName: 'Online' },
        { name: 'SDDC Management', type: 'SDDC Management', state: 2, stateName: 'Online' }] }] };
    // Q1 (crun round 10): the Health Service's faults read, none
    parts.faults = { ok: true, items: [] };
  }
  return { ...(id ? { id } : {}), name, s2d, readAt: new Date().toISOString(), parts };
}

/** C8-11: an S2D cluster's installs go only through cluster runs by default; a spec about the maintenance windows lets
 *  them go outside runs, as an admin would (with a reason) */
export async function allowInstallsOutsideRuns(request: APIRequestContext, headers: Record<string, string>, clusterId: string) {
  const res = await request.put(`${API_URL}/api/v1/clusters/${clusterId}/runs-only`, { headers,
    data: { on: false, reason: 'E2E: this spec is about the maintenance windows' } });
  if (!res.ok()) throw new Error(`runs-only off: ${res.status()} ${await res.text()}`);
}
