import { test, expect, Page } from '@playwright/test';

// Patch pages (explorer, new deployment) follow the selected language (#188): headings, tabs, column headers and buttons
// come from the locale files, the English originals are gone.
async function openIn(page: Page, locale: string, path: string) {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.evaluate((l) => localStorage.setItem('locale', l), locale);
  await page.goto(path, { waitUntil: 'domcontentloaded' });
}

const wizard = {
  de: { heading: 'Neues Patch-Deployment', texts: ['Zurück zu Patches', 'Patches auswählen', 'Ring und Richtlinie wählen'] },
  es: { heading: 'Nuevo despliegue de parches', texts: ['Volver a parches', 'Seleccionar parches', 'Elegir anillo y directiva'] },
};

const explorer = {
  de: { heading: 'Patch-Explorer', buttons: ['Nach Node', 'Nach Update', 'Verlauf', 'Jetzt scannen'] },
  es: { heading: 'Explorador de parches', buttons: ['Por nodo', 'Por actualización', 'Historial', 'Escanear ahora'] },
};

for (const locale of ['de', 'es'] as const) {
  test(`new patch deployment in ${locale}`, async ({ page }) => {
    const want = wizard[locale];
    await openIn(page, locale, '/patches/deployments/new');
    await expect(page.getByRole('heading', { level: 1, name: want.heading })).toBeVisible();
    for (const text of want.texts) {
      await expect(page.getByText(text, { exact: true }).first()).toBeVisible();
    }
    for (const english of ['Back to Patches', 'New Patch Deployment', 'Select Patches', 'Choose Ring & Policy']) {
      await expect(page.getByText(english, { exact: true })).toHaveCount(0);
    }
  });

  test(`patch explorer in ${locale}`, async ({ page }) => {
    const want = explorer[locale];
    await openIn(page, locale, '/patches/explorer');
    await expect(page.getByRole('heading', { level: 1, name: want.heading })).toBeVisible();
    for (const name of want.buttons) {
      await expect(page.getByRole('button', { name, exact: true })).toBeVisible();
    }
    for (const english of ['By Node', 'By Update', 'Scan Now']) {
      await expect(page.getByRole('button', { name: english, exact: true })).toHaveCount(0);
    }
  });
}
