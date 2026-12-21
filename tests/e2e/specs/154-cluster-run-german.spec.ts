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
    const cluster = { member: true, state: 'member', name: clusterName, nodes: Object.values(names), s2d: kind === 's2d', error: null, runVersion: 4,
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
});
}

/** The lines of a text that still have an English word once names, IDs, commands and values from Windows are taken out */
function englishIn(text: string, names: Record<string, string>, clusterName: string): string[] {
  const keep = (line: string) => !/^\s*>/.test(line) && !/(Suspend|Resume|Move|Enable|Disable|Get|Start|Install|Restart)-[A-Z][A-Za-z]+/.test(line);
  return text.split('\n').filter(keep).map((line) => {
    let l = line;
    for (const n of [...Object.values(names), clusterName]) l = l.split(n).join('');
    // values read from Windows, WMI names and the agent's part IDs (nodes, roles, ...) are no sentence of ours
    l = l.replace(/\b(MSCluster|MSFT|Msvm|Win32)_[A-Za-z_.]+/g, '').replace(/HKLM\\[^\s;)]+/g, '').replace(/https?:\/\/\S+/g, '')
      .replace(/AUOptions \d/g, '').replace(/\b(nodes|roles|virtualDisks|pools|disks|jobs|csvs)(?=,| \d+ ms| gelesen)/g, '').replace(/\bS2D on\b/g, '').replace(/\bNot initiated\b/g, '');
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
