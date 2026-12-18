import { test, expect, type Route } from '@playwright/test';

// R6-7: a search kept in the URL must not lose keystrokes (useUrlText). The field keeps its own text, the URL follows
// 300 ms after the last key, and the URL is never read back into the field while it has the focus.

const user = { id: 'review-user', username: 'review', is_active: true, is_superuser: true, roles: ['admin'] };
const json = (route: Route, body: unknown) => route.fulfill({ json: body });
const searches: string[] = [];

test.beforeEach(async ({ page }) => {
  searches.length = 0;
  await page.addInitScript((account) => {
    localStorage.setItem('token', 'synthetic-review-token');
    localStorage.setItem('user', JSON.stringify(account));
    localStorage.setItem('locale', 'en');
  }, user);
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/auth/me')) return json(route, user);
    if (url.pathname.endsWith('/auth/permissions')) return json(route, { permissions: ['*'] });
    if (url.pathname.endsWith('/api/v1/clusters')) {
      searches.push(url.searchParams.get('search') ?? '');
      await new Promise((resolve) => setTimeout(resolve, 150));  // a list that answers while the user still types
      return json(route, { clusters: [], total: 0 });
    }
    if (url.pathname.endsWith('/alert-history')) return json(route, []);
    return json(route, {});
  });
});

test('the clusters search keeps every key typed at full speed, the URL follows, Back/links restore it', async ({ page }) => {
  await page.goto('/clusters');
  const field = page.getByTestId('clusters-search');
  await field.click();
  await field.pressSequentially('srv-debian13');  // no delay between the keys
  await expect(field).toHaveValue('srv-debian13');
  await expect(page).toHaveURL(/\/clusters\?q=srv-debian13$/);
  await expect.poll(() => searches.at(-1)).toBe('srv-debian13');
  await field.pressSequentially('-cl');  // more keys after the URL was written
  await expect(field).toHaveValue('srv-debian13-cl');
  await expect(page).toHaveURL(/q=srv-debian13-cl$/);

  // a URL change from outside while the field has the focus does not overwrite what is typed ...
  await page.evaluate(() => window.history.pushState(null, '', '/clusters?q=other'));
  await expect(field).toHaveValue('srv-debian13-cl');
  // ... and shows once it has not: on blur, and on Back/Forward
  await field.blur();
  await expect(field).toHaveValue('other');
  await page.goBack();
  await expect(page).toHaveURL(/q=srv-debian13-cl$/);
  await expect(field).toHaveValue('srv-debian13-cl');

  await page.reload();
  await expect(page.getByTestId('clusters-search')).toHaveValue('srv-debian13-cl');
});
