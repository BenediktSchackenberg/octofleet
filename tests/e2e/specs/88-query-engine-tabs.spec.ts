import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { API_URL, answerConfirm, answerPrompt, getAuthHeaders, noNativeDialogs } from './helpers';

// The tabs History, Saved, Schedules and Dashboards with real entries. The page read other names than the server
// sends: the history was always empty, a saved query opened as an empty one, widgets never showed data.

const Q = `${API_URL}/api/v1/query`;
const mark = () => `e2e-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

async function openTab(page: Page, tab: string, locale = 'en') {
  noNativeDialogs(page);
  await page.addInitScript((l) => localStorage.setItem('locale', l), locale);
  await page.goto(`/query${tab ? `?tab=${tab}` : ''}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('tab', { selected: true })).toBeVisible();
}

async function save(request: APIRequestContext, name: string, fields: Record<string, unknown> = {}) {
  const r = await request.post(`${Q}/saved`, { headers: await getAuthHeaders(), data: {
    name, query_dsl: { from: 'nodes', select: ['os_name', 'count'], orderBy: [{ field: 'count', direction: 'desc' }], limit: 25 }, ...fields } });
  expect(r.ok()).toBe(true);
  return (await r.json()).id as string;
}
const removeSaved = async (request: APIRequestContext, id: string) => { await request.delete(`${Q}/saved/${id}`, { headers: await getAuthHeaders() }); };

test('history: a query that ran is listed, found, opened, saved and cleared', async ({ page, request }) => {
  const host = mark();
  const headers = await getAuthHeaders();
  await request.post(`${Q}/execute`, { headers, data: { from: 'nodes', joins: [{ table: 'system_current', type: 'inner' }], select: ['hostname'],
    where: [{ field: 'hostname', op: '=', value: host }], orderBy: [{ field: 'hostname', direction: 'desc' }], limit: 50 } });
  await openTab(page, 'history');
  await expect(page.getByTestId('query-stats')).toContainText(/Your queries: ?\d+/);
  await expect(page.getByTestId('query-stats')).toContainText('Most queried table:');

  // the server searches; the filter is in the URL and survives a reload
  await page.getByTestId('history-search').fill(host);
  const row = page.getByTestId('history-row');
  await expect(row).toHaveCount(1);
  await expect(page).toHaveURL(new RegExp(`q=${host}`));
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(row).toHaveCount(1);
  await expect(row).toContainText('OK');
  await expect(row).toContainText(`FROM nodes JOIN system_current WHERE hostname = ${host}`);
  await row.getByTitle('Show the SQL').click();
  await expect(page.getByText(/SELECT "nodes"\."hostname"/)).toBeVisible();

  await row.getByRole('button', { name: 'Save' }).click();
  await answerPrompt(page, 'prompt-dialog', `${host} kept`, 'Save this query');
  await expect(page.getByText(`"${host} kept" saved`)).toBeVisible();

  // opened in the builder with everything it had
  await row.getByRole('button', { name: 'Open' }).click();
  await expect(page.getByRole('tab', { name: 'Query builder' })).toHaveAttribute('aria-selected', 'true');
  const run = page.waitForRequest((r) => r.url().endsWith('/query/execute'));
  await page.getByRole('button', { name: 'Run query' }).click();
  expect((await run).postDataJSON()).toMatchObject({ from: 'nodes', joins: [{ table: 'system_current' }], select: ['hostname'],
    where: [{ field: 'hostname', op: '=', value: host }], orderBy: [{ field: 'hostname', direction: 'desc' }], limit: 50 });

  const saved = await (await request.get(`${Q}/saved?limit=5&q=${host}`, { headers })).json();
  expect(saved.total).toBe(1);
  expect(saved.items[0].is_public).toBe(false);
  await removeSaved(request, saved.items[0].id);

  await page.getByRole('tab', { name: 'History' }).click();
  await page.getByRole('button', { name: 'Clear history' }).click();
  await answerConfirm(page, 'confirm-dialog', false, 'Clear your query history?');
  await expect(row.first()).toBeVisible();
  await page.getByRole('button', { name: 'Clear history' }).click();
  await answerConfirm(page, 'confirm-dialog', true, 'Clear your query history?');
  await expect(page.getByText(/No queries yet/)).toBeVisible();
  await expect(page.getByTestId('query-stats')).toContainText(/Your queries: ?0/);
});

test('saved: save, open, change, run, edit, duplicate and delete', async ({ page, request }) => {
  const name = mark();
  await openTab(page, '');
  await page.getByRole('button', { name: 'Save query' }).click();
  const form = page.getByTestId('saved-query-form');
  await form.getByLabel('Query name').fill(name);
  await form.getByLabel('Description').fill('Nodes of the second floor');
  await form.getByLabel('Tags (comma-separated)').fill(`${name}-tag, other`);
  await expect(form.getByLabel('Public')).not.toBeChecked();
  await form.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText(`"${name}" saved`)).toBeVisible();

  await page.getByRole('tab', { name: 'Saved' }).click();
  await page.getByTestId('saved-search').fill('second floor');
  const row = page.getByTestId('saved-row').filter({ hasText: name });
  await expect(row).toHaveCount(1);
  await expect(row).toContainText('Private');

  // open it, change it, save the changes
  await row.getByRole('button', { name, exact: true }).click();
  await page.locator('select').filter({ hasText: '10000 rows' }).selectOption('250');
  await page.getByRole('button', { name: `Save changes to ${name}` }).click();
  await expect(page.getByText(`"${name}" saved`).first()).toBeVisible();

  // a tag is a filter of its own
  await page.getByRole('tab', { name: 'Saved' }).click();
  await page.getByLabel('Tag', { exact: true }).selectOption(`${name}-tag`);
  await expect(page.getByTestId('saved-row')).toHaveCount(1);
  await row.getByRole('button', { name: 'Run' }).click();
  const result = page.getByTestId('saved-result');
  await expect(result).toContainText(/\d+ rows in/);
  await result.getByRole('button', { name: 'Close' }).click();
  await expect(row.getByRole('cell').nth(3)).toHaveText('1');

  await row.getByRole('button', { name: 'Edit' }).click();
  await page.getByRole('dialog').getByLabel('Query name').fill(`${name} new`);
  await page.getByRole('dialog').getByLabel('Public').check();
  await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click();
  await expect(row).toContainText(`${name} new`);
  await expect(row).toContainText('Public');

  await row.getByRole('button', { name: 'Duplicate' }).click();
  await expect(page.getByTestId('saved-row')).toHaveCount(2);
  const headers = await getAuthHeaders();
  const both = await (await request.get(`${Q}/saved?limit=5&q=${name}`, { headers })).json();
  expect(both.items.map((q: { query_dsl: string }) => JSON.parse(q.query_dsl).limit)).toEqual([250, 250]);
  for (const left of [1, 0]) {
    await page.getByTestId('saved-row').first().getByRole('button', { name: 'Delete' }).click();
    await answerConfirm(page, 'confirm-dialog', true, 'Delete the saved query');
    await expect(page.getByTestId('saved-row')).toHaveCount(left);
  }
  await expect(page.getByText('Nothing found with these filters.')).toBeVisible();
});

test('saved: a query of an older version opens with its table, filter and sort order', async ({ page, request }) => {
  const name = mark();
  const ids = [
    await save(request, `${name} a`, { query_dsl: { from: 'nodes', join: 'system_current', select: ['hostname'], where: [{ field: 'os_name', op: 'LIKE', value: '%Windows%' }],
      orderBy: [{ field: 'hostname', dir: 'DESC' }], limit: 7 } }),
    await save(request, `${name} b`, { query_dsl: { from: 'nodes', select: ['*'], order_by: [{ field: 'last_seen', direction: 'DESC' }] } }),
  ];
  const expected = [
    { joins: [{ table: 'system_current' }], where: [{ field: 'os_name', op: 'ilike', value: '%Windows%' }], orderBy: [{ field: 'hostname', direction: 'desc' }], limit: 7 },
    { orderBy: [{ field: 'last_seen', direction: 'desc' }], limit: 100 },
  ];
  await openTab(page, `saved&q=${name}`);
  for (const [i, letter] of ['a', 'b'].entries()) {
    await page.getByRole('button', { name: `${name} ${letter}`, exact: true }).click();
    const run = page.waitForRequest((r) => r.url().endsWith('/query/execute'));
    await page.getByRole('button', { name: 'Run query' }).click();
    expect((await run).postDataJSON()).toMatchObject(expected[i]);
    await expect(page.getByText(/\d+ rows returned/)).toBeVisible();
    await page.getByRole('tab', { name: 'Saved' }).click();
    await page.getByTestId('saved-search').fill(name);
  }
  for (const id of ids) await removeSaved(request, id);
});

test('saved: the server pages the list', async ({ page, request }) => {
  const name = mark();
  const ids = await Promise.all(Array.from({ length: 51 }, (_, i) => save(request, `${name} ${i}`)));
  await openTab(page, `saved&q=${name}`);
  await expect(page.getByTestId('saved-row')).toHaveCount(50);
  await expect(page.getByText('1-50 of 51')).toBeVisible();
  await page.getByRole('button', { name: 'Next' }).click();
  await expect(page.getByTestId('saved-row')).toHaveCount(1);
  // the last entry of the last page is deleted: the page before is shown
  await page.getByTestId('saved-row').getByRole('button', { name: 'Delete' }).click();
  await answerConfirm(page, 'confirm-dialog', true, 'Delete the saved query');
  await expect(page.getByTestId('saved-row')).toHaveCount(50);
  await Promise.all(ids.map((id) => removeSaved(request, id)));
});

test('schedules: create, run now with its result, switch off, delete', async ({ page, request }) => {
  const name = mark();
  const id = await save(request, `${name} query`);
  await openTab(page, 'schedules');
  await page.getByRole('button', { name: 'New schedule' }).click();
  const form = page.getByTestId('schedule-form');
  await form.getByLabel('Schedule name').fill(name);
  await form.getByRole('combobox', { name: 'Saved query' }).fill(name);
  await page.getByRole('option', { name: `${name} query` }).click();
  await form.getByLabel('Output format').selectOption('csv');
  await form.getByRole('button', { name: 'Create' }).click();
  const row = page.getByTestId('schedule-row').filter({ hasText: name });
  await expect(row).toContainText('Daily (midnight)');
  await expect(row).toContainText('CSV');

  await row.getByTitle('Recent results').click();
  await expect(page.getByTestId('schedule-results')).toContainText('No results yet');
  await row.getByRole('button', { name: 'Run now' }).click();
  await expect(row).toContainText('OK');
  await expect(page.getByTestId('schedule-results').getByRole('listitem')).toHaveCount(1);
  await expect(page.getByTestId('schedule-results')).toContainText(/20\d\d/);
  await row.getByRole('switch').click();
  await expect(row.getByRole('switch')).toHaveAttribute('aria-checked', 'false');
  await row.getByRole('button', { name: 'Delete' }).click();
  await answerConfirm(page, 'confirm-dialog', true, name);
  await expect(row).toHaveCount(0);
  await removeSaved(request, id);
});

test('dashboards: widgets show the rows of their query, in their order', async ({ page, request }) => {
  const name = mark();
  const headers = await getAuthHeaders();
  await request.post(`${API_URL}/api/v1/inventory/full`, { headers, data: { hostname: name, nodeId: name, hardware: { cpu: { name: 'Test CPU', cores: 2 } } } });
  const query = { from: 'nodes', select: ['hostname'], where: [{ field: 'hostname', op: '=', value: name }] };
  const good = await save(request, `${name} good`, { query_dsl: query });
  const bad = await save(request, `${name} bad`, { query_dsl: { from: 'nodes', limit: 99999 } });
  await openTab(page, 'dashboards');
  await page.getByRole('button', { name: 'New dashboard' }).click();
  await page.getByTestId('dashboard-form').getByLabel('Dashboard name').fill(name);
  await page.getByTestId('dashboard-form').getByRole('button', { name: 'Save' }).click();
  await expect(page.getByTestId('dashboard')).toContainText('No widgets yet.');

  const add = async (title: string, saved: string, show: string, place?: string) => {
    await page.getByRole('button', { name: 'Add widget' }).click();
    const form = page.getByTestId('widget-form');
    await form.getByRole('combobox', { name: 'Saved query' }).fill(saved);
    await page.getByRole('option', { name: saved }).click();
    await form.getByLabel('Widget title').fill(title);
    await form.getByLabel('Show as').selectOption(show);
    if (place) await form.getByLabel('Position').fill(place);
    await form.getByRole('button', { name: 'Add', exact: true }).click();
    await expect(form).toHaveCount(0);
  };
  await add('Second', `${name} good`, 'table');
  await add('First', `${name} good`, 'number', '0');
  await add('Broken', `${name} bad`, 'list');
  const widgets = page.getByTestId('widget');
  await expect(widgets.getByRole('heading')).toHaveText(['First', 'Second', 'Broken']);
  await expect(widgets.nth(0)).toContainText(name);
  await expect(widgets.nth(1).getByRole('columnheader', { name: 'hostname' })).toBeVisible();
  await expect(widgets.nth(1).getByRole('cell', { name })).toBeVisible();
  await expect(widgets.nth(2).getByRole('alert')).toContainText('This saved query cannot run: limit');

  // the dashboard is in the URL; change a widget, remove one, delete the dashboard
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(widgets.nth(0)).toContainText(name);
  await widgets.nth(1).getByRole('button', { name: 'Edit' }).click();
  await page.getByLabel('Show as').selectOption('list');
  await page.getByTestId('widget').nth(1).getByRole('button', { name: 'Save' }).click();
  await expect(widgets.nth(1).getByRole('listitem')).toHaveText([name]);
  await widgets.nth(2).getByRole('button', { name: 'Remove' }).click();
  await answerConfirm(page, 'confirm-dialog', true, 'Broken');
  await expect(widgets).toHaveCount(2);
  await page.getByRole('button', { name: 'Edit dashboard' }).click();
  await page.getByTestId('dashboard-form').getByLabel('Dashboard name').fill(`${name} new`);
  await page.getByTestId('dashboard-form').getByRole('button', { name: 'Save' }).click();
  await expect(page.getByTestId('dashboard').getByRole('heading', { name: `${name} new` })).toBeVisible();
  await page.getByRole('button', { name: 'Delete dashboard' }).click();
  await answerConfirm(page, 'confirm-dialog', true, `${name} new`);
  await expect(page.getByTestId('dashboard')).toHaveCount(0);
  for (const id of [good, bad]) await removeSaved(request, id);
});

test('a list that does not load says why and can be loaded again', async ({ page }) => {
  let broken = true;
  await page.route(/\/api\/v1\/query\/(history|saved|schedules|dashboards)(\?|$)/, async (route) => {
    if (broken) await route.fulfill({ status: 503, json: { detail: 'Database unavailable' } });
    else await route.fulfill({ json: /history|saved/.test(route.request().url()) ? { items: [], total: 0, categories: [], tags: [] } : [] });
  });
  await openTab(page, 'history');
  for (const [tab, empty] of [['History', 'No queries yet'], ['Saved', 'No saved queries yet'], ['Schedules', 'No schedules yet'], ['Dashboards', 'No dashboards yet']]) {
    broken = true;
    await page.getByRole('tab', { name: tab }).click();
    if (tab === 'History') await page.reload({ waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('alert').filter({ hasText: 'Database unavailable' })).toBeVisible();
    broken = false;
    await page.getByRole('button', { name: 'Retry' }).click();
    await expect(page.getByText(empty)).toBeVisible();
  }
});
