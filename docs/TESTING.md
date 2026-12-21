# Frontend Testing

Automated E2E tests using Playwright.

## Self-contained regression checks

The PR regression suite starts its own frontend on `127.0.0.1:3107` and intercepts every
API request with fixtures. It needs no running fleet, account, agent or backend:

```bash
cd frontend
npm ci
npx playwright install chromium
npm run test:regressions
```

It checks node-ID selection, CVE pagination beyond 1,000 entries, filter resets,
retrying a failed page, and Windows/Linux performance bookmarks.

Backend unit and database regressions run with Python 3.12 and a disposable TimescaleDB
instance. Set `TEST_DATABASE_URL` to that instance (the existing database tests create
temporary databases, so the test user needs `CREATEDB`), then run:

```bash
pip install -r backend/requirements.txt pytest
cd backend
JWT_SECRET=regression-tests-only python -m pytest tests -q
```

Without `TEST_DATABASE_URL`, database tests are skipped. The new fix-offer tests use
connection-local temporary tables and cover kernel image flavours and exact node/CVE
membership. `.github/workflows/regressions.yml` runs both suites on pull requests;
the Windows workflow runs TPM schema, security values, LAPS and event-log checks.

Security regressions include real database transactions for role editing and assignment,
administrator account protection, and revocation of existing HTTP, SSE and WebSocket tokens
(`backend/tests/test_role_security.py`). The remediation database test verifies that jobs stay
unclaimed until both approval and the required maintenance window allow execution.

On Windows, `dotnet run --project tests/OctofleetAgent.KeyProtection.Tests -c Release` checks
the agent folder's in-memory ACL policy and DPAPI round trips with synthetic keys. It neither
opens production configuration files nor changes filesystem permissions. The Windows workflow
runs this check automatically; cross-account decryption and installer ACL application still
require a separate installation test.

`setup.sh` (first-start `.env` with random secrets) has a shell test without docker or network:
`bash tests/setup/setup.test.sh` - fresh file with mode 600, a second run changes nothing, a
partial `.env` is completed but never overwritten, an existing database without `DB_PASSWORD`
is refused, and the `/dev/urandom` fallback without openssl.

Secret scanning: `.github/workflows/secret-scan.yml` runs gitleaks (rules and test-fixture
allowlist in `.gitleaks.toml`) over the commits a push or pull request adds. Locally:
`docker run --rm -v "$PWD:/repo" zricethezav/gitleaks:v8.21.2 dir /repo --config /repo/.gitleaks.toml --redact`.

The combined PR review and its validation limits are recorded in
[archive/reports/PR-REVIEW-2026-11-30.md](archive/reports/PR-REVIEW-2026-11-30.md).

## Quick Start

```bash
cd frontend

# Install dependencies
npm install

# Run all tests
npm test

# Run tests with UI
npm run test:ui

# View test report
npm run test:report
```

## Test Structure

```
tests/
├── navigation.spec.ts     # Basic navigation between pages
├── dashboard.spec.ts      # Dashboard display + API integration
├── nodes.spec.ts          # Node list + detail views
├── jobs.spec.ts           # Job creation + listing
└── groups-packages.spec.ts # Groups and Packages CRUD
```

## Test Categories

### UI Tests
- Navigation between all pages
- Page loading and content display
- Dialog/modal interactions
- Form submissions

### API Integration Tests
- Backend reachability
- CRUD operations (Create, Read, Update, Delete)
- Data validation

## Requirements

- Backend running at `http://192.168.0.5:8080`
- Frontend running at `http://localhost:3000` (auto-started by Playwright)
- At least one connected node for full test coverage

## Running Specific Tests

```bash
# Run only navigation tests
npx playwright test navigation

# Run only API tests
npx playwright test --grep "API"

# Run in headed mode (see browser)
npx playwright test --headed

# Debug mode
npx playwright test --debug
```

## Test Results

Results are saved to:
- `test-results/html-report/` - HTML report
- `test-results/results.json` - JSON results
- Screenshots on failure in `test-results/`

## CI Integration

Tests can run in CI with:

```yaml
- name: Run Playwright Tests
  run: |
    cd frontend
    npm ci
    npx playwright install chromium
    npm test
```

## Coverage Summary

| Area | Tests | Coverage |
|------|-------|----------|
| Navigation | 5 | All main routes |
| Dashboard | 6 | Stats, API health |
| Nodes | 8 | List, detail, tabs |
| Jobs | 7 | CRUD, creation flow |
| Groups/Packages | 6 | CRUD operations |
| **Total** | **32** | Core functionality |

## Extending Tests

Add new test files in `tests/` with the `.spec.ts` extension.

Example:

```typescript
import { test, expect } from '@playwright/test';

test.describe('My Feature', () => {
  test('should do something', async ({ page }) => {
    await page.goto('/my-page');
    await expect(page.locator('text=Expected')).toBeVisible();
  });
});
```
