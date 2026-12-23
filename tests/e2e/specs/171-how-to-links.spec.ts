import { test, expect, type Locator } from '@playwright/test';
import { fetchRouted } from './helpers';

// Settings -> Discovery -> Active Directory: a DC without an LDAPS certificate (it closes the TLS handshake). Its two
// help links are on a line of their own BELOW the text - "How to:" once, short labels separated by " · ", "(docs)"
// once - instead of following the error inline and touching each other (they read as one link). The server's list is
// kept and one LDAPS source is added with the backend's own message (discovery_trust.diagnose_tls) as its last error and
// as a skipped DC's reason. Light and dark.
const TLS = 'dc02.e2e.example.test:636 closed the TLS handshake - the server has no certificate for LDAPS (a domain '
  + 'controller needs one from a Domain Controller or Kerberos Authentication template of AD CS, or, without a CA, '
  + 'create a self-signed certificate on the DC and pin it under Trusted certificates)';
const LINE = 'How to: Self-signed DC certificate · LDAPS certificate on the DC (docs)';

/** The help line is below the text it belongs to (its top at or under the text's bottom); its links do not touch: on one
 *  line with " · " between them, or - in a narrow column - the second on a line below; a label never breaks inside */
async function belowAndApart(text: Locator, help: Locator, oneLine: boolean) {
  const t = (await text.boundingBox())!;
  const h = (await help.boundingBox())!;
  expect(h.y).toBeGreaterThanOrEqual(t.y + t.height - 1);
  const links = help.getByRole('link');
  const [a, b] = [(await links.nth(0).boundingBox())!, (await links.nth(1).boundingBox())!];
  const lineHeight = await links.nth(0).evaluate((el) => parseFloat(getComputedStyle(el).lineHeight));
  for (const box of [a, b]) expect(box.height).toBeLessThan(lineHeight * 1.5);
  if (oneLine || Math.abs(a.y - b.y) < 2) {
    expect(Math.abs(a.y - b.y)).toBeLessThan(2);
    expect(b.x - (a.x + a.width)).toBeGreaterThan(8);
  } else {
    expect(b.y).toBeGreaterThanOrEqual(a.y + a.height - 1);
  }
}

for (const scheme of ['light', 'dark'] as const) {
test(`discovery AD: a DC's help links are on a line of their own below the error (${scheme})`, async ({ page }) => {
  const id = crypto.randomUUID();
  const source = {
    id, name: `E2E-LDAPS-${scheme}`, mode: 'ldap', domain: 'e2e.example.test', host: null, last_dc: 'dc01.e2e.example.test',
    last_skipped: [{ dc: 'dc02.e2e.example.test', reason: TLS }], last_result: null, base_dns: ['DC=e2e,DC=example,DC=test'],
    enabled: true, credential_id: null, ldap_filter: null, search_scope: 'subtree', schedule_minutes: 60, stale_days: 30,
    last_run_at: new Date().toISOString(), last_error: TLS, running: false, certificate_expires: null,
  };
  await page.route(/\/api\/v1\/discovery\/sources$/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const got = await fetchRouted(route);
    if (!got) return;
    await route.fulfill({ response: got.response, json: { ...got.json, sources: [...(got.json.sources ?? []), source] } });
  });
  await page.emulateMedia({ colorScheme: scheme });
  await page.setViewportSize({ width: 1400, height: 1000 });
  await page.addInitScript(() => localStorage.setItem('locale', 'en'));
  await page.goto('/settings/discovery/ad', { waitUntil: 'domcontentloaded' });

  // the skipped DC under the source's row: reason, then the help line
  const skipped = page.getByTestId(`discovery-source-skipped-${id}`);
  await expect(skipped).toContainText('dc02.e2e.example.test');
  const help = skipped.getByTestId('discovery-dc-how-to');
  await expect(help).toHaveText(LINE);
  expect((await skipped.innerText()).match(/How to:/g)).toHaveLength(1);
  await expect(help.getByTestId('discovery-no-ca-docs')).toHaveAttribute('href', /docs\/discovery\/ldaps\.md#c-no-ca-a-self-signed-certificate-per-dc$/);
  await expect(help.getByTestId('discovery-ldaps-docs')).toHaveAttribute('href', /docs\/discovery\/ldaps\.md$/);
  await belowAndApart(skipped.locator('li > span.text-muted-foreground').first(), help, true);   // the full width: one line

  // the source's last error (the narrow Last scan column): the same line below it, wrapped between the links only
  const row = page.getByTestId(`discovery-source-${id}`);
  const error = row.getByTestId('discovery-source-error');
  await expect(error.getByTestId('discovery-dc-how-to')).toHaveText(LINE);
  await belowAndApart(error.locator('span').first(), error.getByTestId('discovery-dc-how-to'), false);

  await row.scrollIntoViewIfNeeded();
  await page.getByTestId('discovery-ad-sources').screenshot({ path: `screenshots/discovery-ad-how-to-${scheme}.png` });
});
}
