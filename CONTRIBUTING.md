# Contributing to Octofleet

First off, thank you for considering contributing to Octofleet! It's people like you that make open source awesome.

## Quick Start

1. **Fork the repo** and clone it locally
2. **Set up your environment** (see below)
3. **Pick an issue** - look for `good first issue` labels
4. **Make your changes** in a new branch
5. **Submit a PR** - we'll review it ASAP!

## Development Setup

The runtimes (Node.js, Python, .NET, PostgreSQL/TimescaleDB) and their support ends: [docs/SUPPORTED-RUNTIMES.md](docs/SUPPORTED-RUNTIMES.md).

### Backend (Python/FastAPI)

```bash
cd backend
python -m venv venv
source venv/bin/activate  # or `venv\Scripts\activate` on Windows
pip install -r requirements.txt
uvicorn main:app --reload
```

### Frontend (Next.js)

```bash
cd frontend
npm install
npm run dev
```

### Windows Agent (C#/.NET 10)

```bash
dotnet build src/OctofleetAgent.Service/OctofleetAgent.Service.csproj -p:EnableWindowsTargeting=true
```

## Project Structure

```
octofleet/
├── backend/           # FastAPI REST API
├── frontend/          # Next.js Web UI
├── src/                 # Windows service and screen helper (C#)
├── linux-agent/       # Bash agent for Linux
├── installer/         # WiX installer & scripts
├── tests/             # E2E and API tests
└── docs/              # Documentation
```

## Good First Issues

Look for issues labeled `good first issue` - these are specifically chosen for newcomers:

- They have clear requirements
- They don't require deep knowledge of the codebase
- We'll help you if you get stuck!

## Code Style

- **Python**: Follow PEP 8, use type hints
- **TypeScript**: Prettier + ESLint (run `npm run lint`)
- **C#**: Standard .NET conventions

## Windows Codes (CIM/WMI, Win32, HRESULT, exit codes)

Standing rule: **look every code up, never write one from memory.** Every status, state, type or error code the code decides by or shows - CIM/WMI ValueMaps (`MSFT_PhysicalDisk.OperationalStatus`, `MSCluster_Node.State`, ...), Win32 and cluster error codes, HRESULTs, Windows Update result codes, exit codes - comes from the vendor's documentation (learn.microsoft.com) and, where a real machine can read it, is matched against a real read (Windows' own class definition or a value read on the lab). A memorised code was wrong before: the agent took `0xD012` for "In Maintenance Mode" (it is `MSFT_Disk`'s "No Media"); Windows says `0xD016`, and a whole cluster run stopped on it.

- **Where they live:** one file per class with the doc URL in a comment - agent `src/OctofleetAgent.Service/Cluster/Codes/`, backend `backend/cim_codes/`, frontend `frontend/src/lib/cim-codes/`. Use the named constants; no bare numbers in the code that decides.
- **Decide by codes, never by names:** Windows gives the names in the server's language ("In Ordnung" on a German server). A value without a code is unknown, and unknown is never healthy.
- **Pinned:** `tests/OctofleetAgent.Cluster.Tests/CodeTableChecks.cs` and `backend/tests/test_cim_codes.py` hold the documented tables as text (copied from the page or the real read, never from the constants) and pin every constant to them. A new or changed code gets its table line there, with the URL.
- **Test fixtures:** built from real values (a stored inventory, a lab read), not from the constants under test.

## Translations and Dates

The UI is available in English, German and Spanish.

- **Layout:** follow [docs/UI-STYLE.md](docs/UI-STYLE.md) – sections instead of boxes, facts in groups, one table style; a page that is changed moves to it.
- **Text:** add every key to `frontend/src/locales/en.json`, `de.json` and `es.json` and show it with `t("…")` from `useI18n()` – no hardcoded text in components.
- **Dates and numbers:** use `formatDateTime`, `formatDate`, `formatTime` and `formatNumber` from `frontend/src/lib/format.ts` (`formatLocalDate` for a date without a time, such as a release date, so it is not shown as the day before west of UTC) – never the browser's `toLocaleString()`, `toLocaleDateString()` or `toLocaleTimeString()`, which ignore these settings. They follow the language, the time format (12/24 hours) and the date format each user picks in the language menu of the top bar (31.12.2026, 12/31/2026 or 2026-12-31 in every language; "Automatic" follows the language). Where a locale must be passed directly (e.g. `Intl.NumberFormat`), use `localeTag()` – it carries the language and the time format, not the date order. Never a fixed tag such as `"de-DE"`.
- **Check:** `npm run check:i18n` (part of the frontend CI job) parses the components and counts lines that show text without `t()` – JSX text, `placeholder`/`title`/`label`/`description`/`alt`/`aria-label`, messages in `confirm()`, `alert()`, `toast()`, `setError()`, `label`/`title`/`description` in option lists – plus German text and `"de-DE"` in any string. It fails if a file gets more such lines than recorded in `frontend/i18n-baseline.json`; that baseline is empty (`{}`) since the last pages were translated, so any such line fails it. Any `toLocaleString()`, `toLocaleDateString()` or `toLocaleTimeString()` call fails it without a baseline. Mark text that must not be translated (product names, units, code samples) with an `i18n-ignore` comment on the same line. `node scripts/check-i18n.mjs --list` shows every matching line.

## Documentation

Write for an admin who wants to get something done.

- **Order:** what it is in one or two sentences, the steps, a table of settings and limits, troubleshooting.
- **Short:** paragraphs of at most about 60 words, pages of at most about 2,000. Use a table instead of a list of cases.
- **Leave out:** design reasons, history and comparisons with other tools. They belong in the PR text.
- **Big topics:** a folder with an index (`README.md`), one page per task, a reference page if needed, and `how-it-works.md` for developers. Example: [docs/cluster-runs/](docs/cluster-runs/README.md).
- **Changes:** edit the existing text instead of adding another block. When you shorten a page, check that no setting, limit or step gets lost.
- **Look:** Mermaid for diagrams, the icons in `docs/images/icons/` instead of emojis, screenshots in light and dark with example data only. In a table with icons, join icon and name with `&nbsp;` so that they stay on one line.

Rules for the files:

- **Current pages only:** every page under `docs/` is listed in the [docs index](docs/README.md) (discovery pages in [docs/discovery/README.md](docs/discovery/README.md)). A PR that adds, moves or renames a page updates the index and every link to it - no "this page moved" stubs. Plans, reports and old setups go to `docs/archive/`.
- **Images:** only ones a page uses, showing the current UI; a replaced screenshot or logo is removed (it stays in the history).
- **Check:** `npm run check:docs-links` (part of the frontend CI job) fails on a broken link, image or heading anchor in any Markdown file, a page missing from its index, an unused image under `docs/` and a literal `\n` outside code.

## Pull Request Process

1. Start from the current `main` and keep one independently reviewable change in each PR. If several PRs form one feature, link them and say which order they need. Combine tiny follow-up fixes with the feature branch when they cannot stand alone.
2. Test the changed behavior before requesting review. A new Linux agent test (`tests/linux-agent/*.test.sh`) or Windows agent test project (`tests/OctofleetAgent.*.Tests`) needs a step in `.github/workflows/linux-agent-tests.yml` or `windows-tests.yml`.
3. Use the PR template. Give the exact test commands and results, including skipped or failed checks. For Windows service, MSI, update, and security changes, describe the real-node or VM scenario and result. If GitHub Actions did not start, say so; a red check with no steps is not a test result.
4. Open a draft while work or self-review is still in progress. Mark it ready when its dependencies, tests, and rollout impact are clear. Rebase or merge `main` after related PRs land.
5. Put a short release-note line in the PR description. Maintainers collect these in `CHANGELOG.md` when preparing a release, so several parallel PRs do not all edit the same first lines of that file.

Maintainers review related PRs as a batch when several arrive together. The integration branch retains the original commits and receives any conflict fixes; the combined result gets its own build and focused tests before it reaches `main`. A PR that changes production behavior can wait for that batch even when its own diff looks sound.

### Commit Message Format

We use [Conventional Commits](https://www.conventionalcommits.org/):

- `feat:` - New feature
- `fix:` - Bug fix
- `docs:` - Documentation only
- `refactor:` - Code change that neither fixes a bug nor adds a feature
- `test:` - Adding tests
- `chore:` - Maintenance

## Code of Conduct

Be nice. We're all here to learn and build cool stuff together.

## Need Help?

- **Discord**: Link in README
- **Issues**: Open a question issue
- **Discussions**: GitHub Discussions tab

## Recognition

All contributors get:
- Listed in our README
- Our eternal gratitude
- Cool octopus vibes

---

*Happy coding! Let's build something awesome together.*
