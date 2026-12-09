import { test, expect } from '@playwright/test';
import { API_URL, getAuthHeaders } from './helpers';

// Every step of a run is recorded on the server (job_logs: started, completed, retried, cancelled ...),
// but no page showed it. The opened run now has a History list, read only when the run is opened.
for (const scheme of ['light', 'dark'] as const) {
test(`job page: an opened run shows its history (${scheme})`, async ({ page, request }) => {
  const stamp = `${scheme}-${Date.now()}`;
  const hosts = [`e2e-history-a-${stamp}`, `e2e-history-b-${stamp}`];
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  const groupRes = await request.post(`${API_URL}/api/v1/groups`, { headers, data: { name: `e2e-history-${stamp}` } });
  expect(groupRes.ok(), await groupRes.text()).toBeTruthy();
  const groupId = (await groupRes.json()).group.id as string;
  const nodeIds: string[] = [];
  for (const hostname of hosts) {
    expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
      hostname, nodeId: hostname, hardware: { cpu: { name: 'Test CPU', cores: 2 }, ram: { totalGB: 4 } } } })).ok()).toBeTruthy();
    nodeIds.push((await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json()).id);
  }
  expect((await request.post(`${API_URL}/api/v1/groups/${groupId}/members`, { headers, data: { nodeIds } })).ok()).toBeTruthy();
  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: `History check ${stamp}`, targetType: 'group', targetId: groupId, commandType: 'script', commandData: { script: 'echo hi' } } });
  expect(created.ok(), await created.text()).toBeTruthy();
  const jobId = (await created.json()).id as string;

  // node a: the agent runs it and reports exit code 0; node b has not fetched it yet
  const polled = await (await request.get(`${API_URL}/api/v1/jobs/pending/${hosts[0]}`, { headers })).json();
  const instanceId = polled.jobs.find((j: { jobId: string }) => j.jobId === jobId).instanceId as string;
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${instanceId}/start`, { headers })).ok()).toBeTruthy();
  expect((await request.post(`${API_URL}/api/v1/jobs/instances/${instanceId}/result`, { headers, data: {
    status: 'success', exitCode: 0, stdout: 'hi' } })).ok()).toBeTruthy();

  const historyReads: string[] = [];
  page.on('request', (r) => { if (/\/api\/v1\/jobs\/[^/]+\/instances\/[^/]+\/logs/.test(r.url())) historyReads.push(r.url()); });
  await page.emulateMedia({ colorScheme: scheme });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto(`/jobs/${jobId}`, { waitUntil: 'domcontentloaded' });
  const row = page.getByRole('row').filter({ hasText: hosts[0] });
  await expect(row).toBeVisible({ timeout: 15_000 });
  // closed runs: no history is read
  await page.waitForTimeout(1_000);
  expect(historyReads).toEqual([]);

  await row.click();
  const history = page.getByTestId('run-history');
  await expect(history.getByRole('heading', { name: 'History' })).toBeVisible();
  const lines = history.getByRole('listitem');
  await expect(lines).toHaveCount(2);
  // the server's English lines in the user's language (the server's text as hover text)
  await expect(lines.nth(0)).toContainText('Run started');
  await expect(lines.nth(0).getByTitle('Job execution started')).toBeVisible();
  await expect(lines.nth(0)).toContainText('Info');
  await expect(lines.nth(1)).toContainText('Completed with exit code 0');
  // only the opened run's history, read once
  expect(historyReads).toHaveLength(1);
  expect(historyReads[0]).toContain(`/jobs/${jobId}/instances/${instanceId}/logs`);
  await page.screenshot({ path: `screenshots/job-run-history-${scheme}.png` });

  // the other run: nothing recorded yet
  await page.getByRole('row').filter({ hasText: hosts[1] }).click();
  await expect(page.getByTestId('run-history')).toContainText('No steps recorded yet.');
});
}

// The server writes every line in English; the page shows the known ones in the user's language with
// their numbers and states, and any other line as it was sent. The lines of the cancel, timeout and
// late-result notes are the server's exact texts (routers/jobs.py, job_upkeep.py, main.py).
test('job page: the history in the user\'s language, unknown lines as sent', async ({ page, request }) => {
  const stamp = Date.now();
  const hostname = `e2e-history-de-${stamp}`;
  const headers = { ...(await getAuthHeaders()), 'Content-Type': 'application/json' };
  expect((await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: {
    hostname, nodeId: hostname, hardware: { cpu: { name: 'Test CPU', cores: 2 }, ram: { totalGB: 4 } } } })).ok()).toBeTruthy();
  const nodeUuid = (await (await request.get(`${API_URL}/api/v1/nodes/${hostname}`, { headers })).json()).id as string;
  const created = await request.post(`${API_URL}/api/v1/jobs`, { headers, data: {
    name: `History de ${stamp}`, targetType: 'device', targetId: nodeUuid, commandType: 'script', commandData: { script: 'echo hi' } } });
  expect(created.ok(), await created.text()).toBeTruthy();
  const jobId = (await created.json()).id as string;

  const at = (s: number) => new Date(Date.UTC(2026, 11, 7, 10, 0, s)).toISOString();
  const sent = [
    { level: 'info', message: 'Job execution started' },
    { level: 'warn', message: 'Cancelled after the agent received it. The server cannot stop the agent; if it still sends a result, that result replaces this state.' },
    { level: 'warn', message: 'Result arrived after the run was cancelled; it replaces the cancelled state' },
    { level: 'error', message: 'Job completed: exit_code=124' },
    { level: 'info', message: 'Job manually retried' },
    { level: 'error', message: 'No result within the timeout (agent restarted or stopped?) - marked failed 600 s after the start' },
    { level: 'warn', message: 'Result arrived after the run was failed for its timeout; it replaces that state' },
    { level: 'warn', message: 'The agent asked to start the run, which is already cancelled: current agents skip it; an older agent runs it, and its result replaces this state' },
    { level: 'info', message: 'Job completed: exit_code=None' },
    { level: 'info', message: 'Some note a later server writes' },
  ].map((line, i) => ({ ...line, timestamp: at(i) }));
  await page.route(/\/api\/v1\/jobs\/[^/]+\/instances\/[^/]+\/logs/, (route) =>
    route.fulfill({ json: { logs: sent, total: sent.length, limit: 200, truncated: false } }));
  await page.addInitScript(() => localStorage.setItem('locale', 'de'));
  await page.goto(`/jobs/${jobId}`, { waitUntil: 'domcontentloaded' });
  const row = page.getByRole('row').filter({ hasText: hostname });
  await expect(row).toBeVisible({ timeout: 15_000 });
  await row.click();
  const lines = page.getByTestId('run-history').getByRole('listitem');
  await expect(lines).toHaveCount(sent.length);
  const expected = [
    'Lauf gestartet',
    // the same wording as the run's note above the history
    'Abgebrochen, nachdem der Agent den Lauf erhalten hatte. Der Server kann den Agenten nicht stoppen',
    'Ergebnis nach dem Abbruch des Laufs eingetroffen',
    'Beendet mit Exit-Code 124',
    'Manuell wiederholt',
    'Kein Ergebnis innerhalb des Zeitlimits (Agent neu gestartet oder beendet?) - 600 s nach dem Start als fehlgeschlagen markiert',
    'wegen des Zeitlimits als fehlgeschlagen markiert wurde',
    'der bereits den Status Abgebrochen hat',
    'Beendet ohne Exit-Code',
    'Some note a later server writes',
  ];
  for (const [i, text] of expected.entries()) await expect(lines.nth(i)).toContainText(text);
  // a translated line keeps the server's text as hover text; an unknown one is shown as sent, without
  await expect(lines.nth(3).getByTitle('Job completed: exit_code=124')).toBeVisible();
  await expect(lines.nth(9).locator('[title]')).toHaveCount(0);
  await expect(lines.nth(0)).toContainText('Info');
  await expect(lines.nth(1)).toContainText('Warnung');
});
