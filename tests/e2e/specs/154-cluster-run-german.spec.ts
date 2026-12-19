import { test, expect, type APIRequestContext, type Page } from '@playwright/test';
import { readFileSync } from 'fs';
import { join } from 'path';
import { API_URL, getAuthHeaders, runAlone } from './helpers';

// not while spec 146 has Settings -> Failover clusters Off (a run is refused then)
runAlone('failover-clusters');

// C7-1: a run page in German has no English sentence. The agents' reports are what the real planner makes
// (fixtures/cluster-run-texts.json, kept current by the agent's ClusterRun tests): a 3-node S2D cluster with VMs (one
// that is no cluster role) and a 2-node file server cluster without Hyper-V. Names, IDs, values read from Windows and
// the PowerShell commands stay as they are; every sentence of the run (the plan, each step, check and line, the
// would-stop, the timeline) and the copied text is German.
type Report = Record<string, unknown> & { local: Record<string, unknown> };
const FIXTURES = JSON.parse(readFileSync(join(__dirname, 'fixtures', 'cluster-run-texts.json'), 'utf8')) as Record<'s2d' | 'fs', Record<string, Report>>;
const S2D_ID = '6f1c2a10-1111-4b2b-9c3d-0a1b2c3d4e5f';
const FS_ID = '{0a5b8c41-2222-4c1d-8e2f-1a2b3c4d5e6f}';

// lower-case English words that are no German word: one of them outside a name, value or command is an English text
const ENGLISH = /\b(would|the|and|not|every|before|after|with|from|until|which|this|that|its|their|none|been|has|have|were|nothing|only|other|others|should|could|when|where|while|without|because|than|then|these|those|into|about|already|still|of|to|is|are|be|by|for|or|at|it|as|if|on|no|yes|read|moves?|checks?|nodes?|roles?|runs?|stops?|waits?)\b/g;

const ROLES = [
  { name: 'Cluster Group', owner: 'S2N1', preferred: null, type: 1, core: true },
  { name: 'VM1', owner: 'S2N2', preferred: ['S2N2', 'S2N3'], type: 111, core: false },
  { name: 'VM2', owner: 'S2N1', preferred: ['S2N1', 'S2N2'], type: 111, core: false },
  { name: 'VM3', owner: 'S2N3', preferred: ['S2N1', 'S2N3'], type: 111, core: false },
];
const FS_ROLES = [
  { name: 'Cluster Group', owner: 'FSN2', preferred: null, type: 1, core: true },
  { name: 'FS-DATA', owner: 'FSN1', preferred: ['FSN1', 'FSN2'], type: 100, core: false },
];

for (const kind of ['s2d', 'fs'] as const) {
test(`cluster run: a German run page has no English sentence (${kind === 's2d' ? 'S2D with VMs' : 'no Hyper-V'})`, async ({ page, request, context }) => {
  const tag = `${kind}${Date.now().toString(36)}`;
  const fixture = FIXTURES[kind];
  const names = Object.fromEntries(Object.keys(fixture).map((n) => [n, `e2e-${n.toLowerCase()}-${tag}`]));
  const clusterName = `E2E-DE-${tag}`;
  const clusterId = crypto.randomUUID();
  const rename = (text: string) => Object.entries(names).reduce((t, [from, to]) => t.split(from).join(to), text)
    .split(kind === 's2d' ? S2D_ID : FS_ID).join(clusterId).split(kind === 's2d' ? 'S2DCLU' : 'FSCLU').join(clusterName);
  const roles = (kind === 's2d' ? ROLES : FS_ROLES).map((r) => ({
    name: r.name, type: r.type, typeName: r.type === 111 ? 'Virtual Machine' : r.type === 100 ? 'File server' : 'Cluster', isCore: r.core,
    state: 0, stateName: 'Online', ownerNode: names[r.owner], preferredOwners: r.preferred?.map((p) => names[p]) ?? null, resources: [] }));
  const parts: Record<string, unknown> = {
    nodes: { ok: true, ms: 8, items: Object.values(names).map((n) => ({ name: n, state: 0, stateName: 'Up' })) },
    roles: { ok: true, ms: 12, items: roles },
  };
  if (kind === 's2d')
    parts.disks = { ok: true, ms: 9, items: Object.values(names).map((n) => ({ name: n, total: 6, maintenance: 0 })) };
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  for (const [fixtureName, hostname] of Object.entries(names)) {
    const local = JSON.parse(rename(JSON.stringify(fixture[fixtureName].local)));
    const cluster = { member: true, state: 'member', name: clusterName, nodes: Object.values(names), s2d: kind === 's2d', error: null, runVersion: 9,
                      local: { ...local, readAt: new Date().toISOString() },
                      inventory: { id: clusterId, idSource: 'wmi', name: clusterName, s2d: kind === 's2d', readAt: new Date().toISOString(), parts } };
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
  }

  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'de'));
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);

  // the plan before the start, in German
  await page.goto(`/clusters/${clusterId}`, { waitUntil: 'domcontentloaded' });
  const section = page.getByTestId('cluster-runs');
  await section.getByTestId('cluster-run-pretend').click();
  const planPanel = section.getByTestId('cluster-run-plan');
  await expect(planPanel.getByTestId('cluster-run-order').getByRole('row')).toHaveCount(Object.keys(names).length + 1);
  await expectGerman(planPanel, 'plan', names, clusterName);
  await planPanel.getByTestId('cluster-run-start').click();
  await expect(page).toHaveURL(new RegExp(`/clusters/${clusterId}/runs/[0-9a-f-]{36}$`));
  const runId = page.url().split('/').pop()!;

  // the agents answer with the planner's reports, in the server's order
  for (let i = 0; i < Object.keys(names).length; i++) {
    const done = await answerNext(request, names, fixture, rename);
    if (!done) break;
  }
  const run = await (await request.get(`${API_URL}/api/v1/cluster-runs/${runId}`, { headers })).json();
  expect(run.state).toBe('finished');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByTestId('cluster-run-node-1')).toBeVisible({ timeout: 15_000 });
  // every collapsed part open: what is hidden is read as well
  await page.locator('details:not([open])').evaluateAll((all) => all.forEach((d) => d.setAttribute('open', '')));
  await expectGerman(page.getByTestId('cluster-run-page'), 'run page', names, clusterName);
  await page.screenshot({ path: `screenshots/cluster-run-german-${kind}.png`, fullPage: true });

  // a text the run stored in English is on the page in German (the stored English stays the fallback)
  const english = [...new Set(storedEnglish(run))].filter((t) => t.split(' ').length >= 3 && new RegExp(ENGLISH.source).test(t));
  expect(english.length).toBeGreaterThan(20);
  const pageText = await page.getByTestId('cluster-run-page').innerText();
  expect(english.filter((t) => pageText.includes(t))).toEqual([]);

  // Copy as text: in the reader's language
  await page.getByTestId('cluster-run-copy').click();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain(`Octofleet-Clusterlauf ${runId}`);
  expect(englishIn(copied, names, clusterName)).toEqual([]);
  // dep240: no key without its text (round 7 had clusterRuns.copy.done/.stopped under nodeDetail.copy)
  expect(copied).not.toMatch(/\b(clusterRuns|runText)\.[A-Za-z]/);
});
}

// C7-1 for confirmed runs: the page of a confirmed run in German - the step it waits for (the agent's fresh check), what
// each step did (the state before and after, the health reads, the update check's values), the server's own lines (the
// timeline, a skipped step, the stop) and the copied text. The agent's answers are what it makes itself
// (fixtures/cluster-step-texts.json, kept current by the agent's ClusterSteps tests): node S2N2 through its whole turn,
// then S2N3's check before its drain - there the run is stopped with a reason of the admin's own.
type StepFixture = { checks: Record<string, Record<string, Report>>; steps: Record<string, Record<string, unknown>> };
const STEPS = JSON.parse(readFileSync(join(__dirname, 'fixtures', 'cluster-step-texts.json'), 'utf8')) as StepFixture;

test('cluster run: a German confirmed run page has no English sentence (the agent\'s own checks and results, the cluster\'s scripts)', async ({ page, request, context }) => {
  test.setTimeout(180_000);
  const tag = `cf${Date.now().toString(36)}`;
  const names = Object.fromEntries(Object.keys(FIXTURES.s2d).map((n) => [n, `e2e-${n.toLowerCase()}-${tag}`]));
  const clusterName = `E2E-DE-${tag}`;
  const clusterId = crypto.randomUUID();
  const rename = (text: string) => Object.entries(names).reduce((t, [from, to]) => t.split(from).join(to), text)
    .split(S2D_ID).join(clusterId).split('S2DCLU').join(clusterName);
  const roleNames = new Set(ROLES.map((r) => r.name));
  const parts = {
    nodes: { ok: true, ms: 8, items: Object.values(names).map((n) => ({ name: n, state: 0, stateName: 'Up' })) },
    roles: { ok: true, ms: 12, items: ROLES.map((r) => ({ name: r.name, type: r.type, typeName: r.type === 111 ? 'Virtual Machine' : 'Cluster',
      isCore: r.core, state: 0, stateName: 'Online', ownerNode: names[r.owner], preferredOwners: r.preferred?.map((p) => names[p]) ?? null, resources: [] })) },
    disks: { ok: true, ms: 9, items: Object.values(names).map((n) => ({ name: n, total: 6, maintenance: 0 })) },
  };
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const windows: string[] = [];
  try {
    for (const [fixtureName, hostname] of Object.entries(names)) {
      // run protocol 6, a restart pending (each node has something to do), only VMs that are cluster roles
      const local = JSON.parse(rename(JSON.stringify(FIXTURES.s2d[fixtureName].local)));
      local.vms = (local.vms as { name: string }[]).filter((vm) => roleNames.has(vm.name));
      const cluster = { member: true, state: 'member', name: clusterName, nodes: Object.values(names), s2d: true, error: null, runVersion: 9,
                        local: { ...local, readAt: new Date().toISOString(), restartPending: true },
                        inventory: { id: clusterId, idSource: 'wmi', name: clusterName, s2d: true, readAt: new Date().toISOString(), parts } };
      expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
        hostname, nodeId: hostname, system: { os: { name: 'Microsoft Windows Server 2025 Datacenter' }, cluster } } })).ok()).toBeTruthy();
      const id = (await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json()).id as string;
      const w = await request.post(`${API_URL}/api/v1/maintenance-windows`, { headers, data: {
        name: `e2e-crun-de-${tag}-${fixtureName}`, startTime: '00:00', endTime: '23:59:59', daysOfWeek: [1, 2, 3, 4, 5, 6, 7],
        timezone: 'UTC', targetType: 'node', targetId: id } });
      expect(w.ok(), await w.text()).toBeTruthy();
      windows.push((await w.json()).id);
    }
    await page.setViewportSize({ width: 1400, height: 1000 });
    await page.addInitScript(() => localStorage.setItem('locale', 'de'));
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);

    // the cluster's own pre and post scripts: each node's turn starts and ends with one (shown, clicked, run as a job)
    const scripts = await request.put(`${API_URL}/api/v1/clusters/${clusterId}/scripts`, { headers, data: {
      pre: "Write-Output 'bereit'", post: "Write-Output 'fertig'" } });
    expect(scripts.ok(), await scripts.text()).toBeTruthy();
    // the order the agent's answers were made in: S2N2 first, then S2N3 (the cluster's fixed order)
    const order = await request.put(`${API_URL}/api/v1/clusters/${clusterId}/run-order`, { headers, data: { order: [names.S2N2, names.S2N3, names.S2N1] } });
    expect(order.ok(), await order.text()).toBeTruthy();
    const started = await request.post(`${API_URL}/api/v1/clusters/${clusterId}/runs`, { headers, data: { mode: 'confirm' } });
    expect(started.ok(), await started.text()).toBeTruthy();
    const runId = (await started.json()).id as string;
    const runPage = `/clusters/${clusterId}/runs/${runId}`;
    let waitingSeen = false;
    for (let round = 0; round < 120; round++) {
      const run = await (await request.get(`${API_URL}/api/v1/cluster-runs/${runId}`, { headers })).json();
      if (!['running', 'waiting', 'stopping'].includes(run.state)) break;
      if (run.state === 'waiting' && run.phase === 'confirm' && run.waiting) {
        if (!waitingSeen) {
          // the step the run waits for: the agent's fresh check, in German
          await page.goto(runPage, { waitUntil: 'domcontentloaded' });
          await expect(page.getByTestId('cluster-run-waiting')).toBeVisible({ timeout: 15_000 });
          await expectGerman(page.getByTestId('cluster-run-waiting'), 'step it waits for', names, clusterName);
          // the first: the pre script (its text the admin's own, shown as it is)
          await expect(page.getByTestId('cluster-run-waiting')).toContainText(`würde das Vorher-Skript des Clusters auf ${names.S2N2} ausführen`);
          await expect(page.getByTestId('cluster-run-waiting')).toContainText("Write-Output 'bereit'");
          waitingSeen = true;
        }
        if (run.waiting.node === names.S2N3) {
          // the next node's turn: the admin stops the run (own words: no code, shown as written)
          const s = await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/stop`, { headers, data: { reason: 'Wartungsfenster endet' } });
          expect(s.ok(), await s.text()).toBeTruthy();
          continue;
        }
        const c = await request.post(`${API_URL}/api/v1/cluster-runs/${runId}/confirm`, { headers, data: { step: run.currentStep, position: run.position } });
        expect(c.ok(), await c.text()).toBeTruthy();
        continue;
      }
      if (!(await answerStep(request, names, rename))) await page.waitForTimeout(1000);  // the wait after the restart
    }
    const run = await (await request.get(`${API_URL}/api/v1/cluster-runs/${runId}`, { headers })).json();
    expect([run.state, run.outcome]).toEqual(['stopped', 'stopped']);
    expect(run.t?.reason?.c).toBe('finish.stopped_step_because');
    const done = (run.nodes[0].results as { kind: string; step: string; result: string }[]).filter((r) => r.kind === 'step_result');
    // C9-10: the fixture node is Windows Server 2022 (build 20348) - Windows ends the storage maintenance on the resume
    expect(done.map((r) => `${r.step} ${r.result}`)).toEqual(['pre_script done', 'drain done', 'maintenance_on done', 'install skipped',
      'restart done', 'maintenance_off skipped', 'resume done', 'wait_healthy done', 'update_check done', 'failback done', 'post_script done']);

    await page.goto(runPage, { waitUntil: 'domcontentloaded' });
    await expect(page.getByTestId('cluster-run-node-1')).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId('cluster-run-stopped')).toContainText(`Angehalten bei ${names.S2N3}, Schritt Vorher-Skript`);
    await page.locator('details:not([open])').evaluateAll((all) => all.forEach((d) => d.setAttribute('open', '')));
    await expectGerman(page.getByTestId('cluster-run-page'), 'confirmed run page', names, clusterName);
    await page.screenshot({ path: 'screenshots/cluster-run-german-confirm.png', fullPage: true });
    const english = [...new Set(storedEnglish(run))].filter((t) => t.split(' ').length >= 3 && new RegExp(ENGLISH.source).test(t));
    expect(english.length).toBeGreaterThan(20);
    const pageText = await page.getByTestId('cluster-run-page').innerText();
    expect(english.filter((t) => pageText.includes(t))).toEqual([]);
    expect(pageText).toContain('Wartungsfenster endet');

    await page.getByTestId('cluster-run-copy').click();
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    expect(copied).toContain(`Octofleet-Clusterlauf ${runId}`);
    expect(englishIn(copied, names, clusterName)).toEqual([]);
    // dep240: no key without its text (round 7 had clusterRuns.copy.done/.stopped under nodeDetail.copy)
    expect(copied).not.toMatch(/\b(clusterRuns|runText)\.[A-Za-z]/);
  } finally {
    for (const id of windows) await request.delete(`${API_URL}/api/v1/maintenance-windows/${id}`, { headers });
    await request.put(`${API_URL}/api/v1/clusters/${clusterId}/scripts`, { headers, data: { pre: null, post: null } });
  }
});

/** The agent of the node whose step job is pending answers with what it made itself (false: no job is pending) */
async function answerStep(request: APIRequestContext, names: Record<string, string>, rename: (t: string) => string) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  for (const [fixtureName, hostname] of Object.entries(names)) {
    const res = await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers });
    const job = ((await res.json()).jobs as { commandType: string; instanceId: string; commandPayload: string }[])
      .find((j) => ['cluster_pretend', 'cluster_step', 'powershell'].includes(j.commandType));
    if (!job) continue;
    const p = JSON.parse(job.commandPayload);
    let body: Record<string, unknown>;
    if (job.commandType === 'powershell') {
      // the cluster's script: its own output (the admin's words), exit code 0
      expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/start`, { headers })).ok()).toBeTruthy();
      expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/result`, { headers, data: {
        success: true, exitCode: 0, stdout: p.script.includes('bereit') ? 'bereit' : 'fertig', stderr: '' } })).ok()).toBeTruthy();
      return true;
    }
    if (job.commandType === 'cluster_pretend') {
      const check = STEPS.checks[fixtureName]?.[p.from];
      expect(check, `the agent's check of ${fixtureName} before ${p.from}`).toBeTruthy();
      // read now (the server refuses memory values older than 180 min), booted now (after a restart the server asks that
      // the node came back from it)
      const now = new Date().toISOString();
      const report = JSON.parse(rename(JSON.stringify(check)));
      body = { ...report, runId: p.runId, readAt: now, bootedAt: now, local: { ...report.local, readAt: now } };
    } else {
      const result = STEPS.steps[p.step];
      expect(result, `the agent's result of ${p.step}`).toBeTruthy();
      body = { ...JSON.parse(rename(JSON.stringify(result))), runId: p.runId, node: hostname, step: p.step };
    }
    expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/start`, { headers })).ok()).toBeTruthy();
    expect((await request.post(`${API_URL}/api/v1/jobs/instances/${job.instanceId}/result`, { headers, data: {
      success: true, exitCode: 0, stdout: '=== CLUSTER ===\n' + JSON.stringify(body), stderr: '' } })).ok()).toBeTruthy();
    return true;
  }
  return false;
}

/** The lines of a text that still have an English word once names, IDs, commands and values from Windows are taken out */
function englishIn(text: string, names: Record<string, string>, clusterName: string): string[] {
  const keep = (line: string) => !/^\s*>/.test(line) && !/(Suspend|Resume|Move|Enable|Disable|Get|Start|Install|Restart)-[A-Z][A-Za-z]+/.test(line);
  return text.split('\n').filter(keep).map((line) => {
    let l = line;
    for (const n of [...Object.values(names), clusterName]) l = l.split(n).join('');
    // values read from Windows and WMI names are no sentence of ours (C8-3: the parts read are words in German now)
    l = l.replace(/\b(MSCluster|MSFT|Msvm|Win32)_[A-Za-z_.]+/g, '').replace(/HKLM\\[^\s;)]+/g, '').replace(/https?:\/\/\S+/g, '')
      .replace(/AUOptions \d/g, '').replace(/\bS2D on\b/g, '').replace(/\bNot initiated\b/g, '');
    return l.match(ENGLISH) ? `${line.trim()}  <<${[...new Set(l.match(ENGLISH))].join(', ')}>>` : '';
  }).filter((l) => l !== '');
}

async function expectGerman(scope: ReturnType<Page['locator']> | ReturnType<Page['getByTestId']>, where: string, names: Record<string, string>, clusterName: string) {
  const text = await scope.evaluate((el) => {
    const copy = el.cloneNode(true) as HTMLElement;
    copy.querySelectorAll('pre, code, [data-testid="cluster-run-node-queries"]').forEach((c) => c.remove());
    copy.querySelectorAll('*').forEach((c) => c.append('\n'));
    return copy.textContent ?? '';
  });
  expect(englishIn(text, names, clusterName), `English on the German ${where}`).toEqual([]);
}

/** Every text the run stored in English (each has its code next to it: the page shows it in the reader's language) */
function storedEnglish(value: unknown, out: string[] = []): string[] {
  if (Array.isArray(value)) value.forEach((v) => storedEnglish(v, out));
  else if (value && typeof value === 'object') {
    const o = value as Record<string, unknown>;
    if (o.t && typeof o.t === 'object')
      for (const field of Object.keys(o.t as object)) {
        const v = o[field];
        if (typeof v === 'string' && v.length > 0) out.push(v);
        else if (Array.isArray(v)) v.forEach((x) => typeof x === 'string' && out.push(x));
      }
    for (const [k, v] of Object.entries(o)) if (k !== 't') storedEnglish(v, out);
  }
  return out;
}

/** The node whose cluster_pretend job is pending answers with its fixture report (false: no job is pending) */
async function answerNext(request: APIRequestContext, names: Record<string, string>, fixture: Record<string, Report>, rename: (t: string) => string) {
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  let job: { instanceId: string; commandPayload: string } | undefined;
  let fixtureName = '';
  await expect.poll(async () => {
    for (const [name, hostname] of Object.entries(names)) {
      const res = await request.get(`${API_URL}/api/v1/jobs/pending/${hostname}`, { headers });
      job = ((await res.json()).jobs as { commandType: string; instanceId: string; commandPayload: string }[])
        .find((j) => j.commandType === 'cluster_pretend');
      if (job) { fixtureName = name; return true; }
    }
    return false;
  }, { timeout: 15_000 }).toBe(true).catch(() => undefined);
  if (!job) return false;
  const payload = JSON.parse(job.commandPayload);
  const report = JSON.parse(rename(JSON.stringify(fixture[fixtureName])).split('"runId": "RUN"').join(`"runId": "${payload.runId}"`)
    .split('Run RUN ').join(`Run ${payload.runId} `));
  report.runId = payload.runId;
  const iid = job.instanceId;
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${iid}/start`, { headers })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${iid}/result`, { headers, data: {
    success: true, exitCode: 0, stdout: '=== CLUSTER ===\n' + JSON.stringify(report), stderr: '' } })).ok()).toBeTruthy();
  return true;
}
