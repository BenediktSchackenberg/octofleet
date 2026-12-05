import { test, expect, type Page } from '@playwright/test';

// Reports, security activity and service detail follow the selected language (#188).
// Only texts that show without data: headings, tabs, buttons, the "not found" state.

const pages = {
  de: {
    activity: { shown: ['Aktivitäts-Dashboards', 'CSV exportieren', 'Dateiaktivität', 'Benutzeraktivität'], english: ['Activity dashboards', 'Export CSV', 'File activity'] },
    reports: { shown: ['Management-Dashboard', 'Berichtskatalog', 'Geplante Berichte', 'Verlauf'], english: ['Executive dashboard', 'Report catalog', 'Scheduled reports'] },
    service: { shown: ['Service nicht gefunden', 'Zurück zu den Services'], english: ['Service not found', 'Back to services'] },
  },
  es: {
    activity: { shown: ['Paneles de actividad', 'Exportar CSV', 'Actividad de archivos', 'Actividad de usuarios'], english: ['Activity dashboards', 'Export CSV', 'File activity'] },
    reports: { shown: ['Panel ejecutivo', 'Catálogo de informes', 'Informes programados', 'Historial'], english: ['Executive dashboard', 'Report catalog', 'Scheduled reports'] },
    service: { shown: ['Servicio no encontrado', 'Volver a los servicios'], english: ['Service not found', 'Back to services'] },
  },
} as const;

async function expectTexts(page: Page, texts: { shown: readonly string[]; english: readonly string[] }) {
  for (const text of texts.shown) {
    await expect(page.getByText(text, { exact: true }).first()).toBeVisible();
  }
  for (const text of texts.english) {
    await expect(page.getByText(text, { exact: true })).toHaveCount(0);
  }
}

for (const locale of ['de', 'es'] as const) {
  test(`reports pages in ${locale}`, async ({ page }) => {
    await page.goto('/', { waitUntil: 'domcontentloaded' });
    await page.evaluate((l) => localStorage.setItem('locale', l), locale);

    await page.goto('/security/activity', { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(pages[locale].activity.shown[0]);
    await expectTexts(page, pages[locale].activity);

    await page.goto('/reports', { waitUntil: 'domcontentloaded' });
    await expectTexts(page, pages[locale].reports);

    await page.goto('/services/00000000-0000-4000-8000-000000000111', { waitUntil: 'domcontentloaded' });
    await expectTexts(page, pages[locale].service);

    await page.evaluate(() => localStorage.setItem('locale', 'en'));
  });
}
