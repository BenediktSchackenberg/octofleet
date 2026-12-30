# Testing

How to run the tests of Octofleet on your computer. All commands start in the root of the checkout.

| You changed | Run |
|---|---|
| Web UI | [Regression tests](#web-ui-regression-tests), [end-to-end tests](#web-ui-end-to-end-tests) |
| Backend | [Backend tests](#backend-tests) |
| Windows agent | [Windows agent tests](#windows-agent-tests) |
| Linux agent or `setup.sh` | [Shell tests](#shell-tests) |
| Documentation | `cd frontend && npm run check:docs-links` |

## Web UI: regression tests

They start their own web UI on `127.0.0.1:3107` and answer every API request with test data. You need no server, account or agent.

```bash
cd frontend
npm ci
npx playwright install chromium
npm run test:regressions
```

## Web UI: end-to-end tests

> [!WARNING]
> These tests create groups, packages and jobs. Run them against a test server only.

They need:

- A backend on port 8080. Some tests contain its address as `API_URL`. Change it in `frontend/tests/*.spec.ts` to your test server.
- The web UI on port 3000 of the same computer. Playwright starts it if it does not run.
- The password of `admin` in `TEST_PASSWORD`. Without it, `admin` is used.
- At least one connected node.

```bash
cd frontend
npm install
npm test                  # all tests
npm run test:ui           # with a window
npm run test:report       # show the last report
```

Run only some of them:

```bash
npx playwright test navigation       # one file
npx playwright test --grep "API"     # by name
npx playwright test --headed         # show the browser
npx playwright test --debug          # step by step
```

| File in `frontend/tests/` | Tests |
|---|---|
| `auth.setup.ts` | Sign-in, runs first |
| `navigation.spec.ts` | Navigation between the pages |
| `dashboard.spec.ts` | Dashboard and API |
| `nodes.spec.ts` | List and page of a node |
| `jobs.spec.ts` | Create and list jobs |
| `groups-packages.spec.ts` | Groups and packages |
| `deployments.spec.ts` | Deployments |
| `security.spec.ts` | Security pages |
| `regressions/` | The regression tests above |

Results are in `frontend/test-results/`: `html-report/`, `results.json`, and screenshots of failed tests.

### Add a test

Create a file that ends with `.spec.ts` in `frontend/tests/`:

```typescript
import { test, expect } from '@playwright/test';

test.describe('My Feature', () => {
  test('should do something', async ({ page }) => {
    await page.goto('/my-page');
    await expect(page.locator('text=Expected')).toBeVisible();
  });
});
```

## Backend tests

You need Python 3.12. For the database tests, set `TEST_DATABASE_URL` to a TimescaleDB that you can throw away. Its user needs `CREATEDB`. Without the variable, these tests are skipped.

```bash
pip install -r backend/requirements.txt pytest
cd backend
JWT_SECRET=regression-tests-only python -m pytest tests -q
# as in CI, about four times as fast (pip install pytest-xdist): add  -n 4 --dist loadfile
```

## Windows agent tests

Each folder `tests/OctofleetAgent.*.Tests` is a program. Run those that belong to your change, for example on Windows:

```powershell
dotnet run --project tests/OctofleetAgent.KeyProtection.Tests -c Release
```

This one checks the permissions of the agent folder and the encryption with test keys. It changes no files or permissions. Test the installer and the decryption with another account in a real installation.

## Shell tests

```bash
bash tests/setup/setup.test.sh                    # setup.sh, without Docker or network
bash tests/linux-agent/self-update.test.sh        # one of the Linux agent tests
```

## Secret scan

It checks the files for keys and passwords. Rules and exceptions are in `.gitleaks.toml`.

```bash
docker run --rm -v "$PWD:/repo" zricethezav/gitleaks:v8.21.2 dir /repo --config /repo/.gitleaks.toml --redact
```

## Tests on GitHub

| Workflow in `.github/workflows/` | Runs |
|---|---|
| `regressions.yml` | Regression tests of the web UI and the backend |
| `tests.yml` | API and end-to-end tests |
| `linux-agent-tests.yml` | Linux agent |
| `windows-tests.yml` | Windows agent |
| `lint.yml` | Lint, documentation links, translations, build |
| `secret-scan.yml` | Secret scan of new commits |

To run Playwright in your own workflow:

```yaml
- name: Run Playwright Tests
  run: |
    cd frontend
    npm ci
    npx playwright install chromium
    npm test
```

An older review with its test limits is in the [archive](archive/reports/PR-REVIEW-2026-11-30.md).
