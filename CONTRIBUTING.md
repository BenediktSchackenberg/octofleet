# Contributing to Octofleet 🐙

First off, thank you for considering contributing to Octofleet! It's people like you that make open source awesome.

## 🚀 Quick Start

1. **Fork the repo** and clone it locally
2. **Set up your environment** (see below)
3. **Pick an issue** - look for `good first issue` labels
4. **Make your changes** in a new branch
5. **Submit a PR** - we'll review it ASAP!

## 🛠️ Development Setup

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

### Windows Agent (C#/.NET 8)

```bash
cd OctofleetAgent.Service
dotnet build
dotnet run
```

## 📁 Project Structure

```
octofleet/
├── backend/           # FastAPI REST API
├── frontend/          # Next.js Web UI
├── OctofleetAgent.Service/    # Windows Service (C#)
├── OctofleetAgent/    # Windows WPF App (C#)
├── linux-agent/       # Bash agent for Linux
├── installer/         # WiX installer & scripts
├── tests/             # E2E and API tests
└── docs/              # Documentation
```

## 🎯 Good First Issues

Look for issues labeled `good first issue` - these are specifically chosen for newcomers:

- They have clear requirements
- They don't require deep knowledge of the codebase
- We'll help you if you get stuck!

## 📝 Code Style

- **Python**: Follow PEP 8, use type hints
- **TypeScript**: Prettier + ESLint (run `npm run lint`)
- **C#**: Standard .NET conventions

## 🌍 Translations and Dates

The UI is available in English, German and Spanish.

- **Layout:** follow [docs/UI-STYLE.md](docs/UI-STYLE.md) – sections instead of boxes, facts in groups, one table style; a page that is changed moves to it.
- **Text:** add every key to `frontend/src/locales/en.json`, `de.json` and `es.json` and show it with `t("…")` from `useI18n()` – no hardcoded text in components.
- **Dates and numbers:** use `formatDateTime`, `formatDate`, `formatTime` and `formatNumber` from `frontend/src/lib/format.ts` (`formatLocalDate` for a date without a time, such as a release date, so it is not shown as the day before west of UTC) – never the browser's `toLocaleString()`, `toLocaleDateString()` or `toLocaleTimeString()`, which ignore these settings. They follow the language, the time format (12/24 hours) and the date format each user picks in the language menu of the top bar (31.12.2026, 12/31/2026 or 2026-12-31 in every language; "Automatic" follows the language). Where a locale must be passed directly (e.g. `Intl.NumberFormat`), use `localeTag()` – it carries the language and the time format, not the date order. Never a fixed tag such as `"de-DE"`.
- **Check:** `npm run check:i18n` (part of the frontend CI job) parses the components and counts lines that show text without `t()` – JSX text, `placeholder`/`title`/`label`/`description`/`alt`/`aria-label`, messages in `confirm()`, `alert()`, `toast()`, `setError()`, `label`/`title`/`description` in option lists – plus German text and `"de-DE"` in any string. It fails if a file gets more such lines than recorded in `frontend/i18n-baseline.json`, which holds the existing backlog. Any `toLocaleString()`, `toLocaleDateString()` or `toLocaleTimeString()` call fails it without a baseline. Mark text that must not be translated (product names, units, code samples) with an `i18n-ignore` comment on the same line. `node scripts/check-i18n.mjs --list` shows every matching line; after translating a page, lower the baseline with `node scripts/check-i18n.mjs --update` and commit it.

## 🔀 Pull Request Process

1. Create a branch: `git checkout -b feature/my-feature`
2. Make your changes
3. Test locally. A new Linux agent test (`tests/linux-agent/*.test.sh`) or Windows agent test project (`tests/OctofleetAgent.*.Tests`) needs its step in `.github/workflows/linux-agent-tests.yml` or `windows-tests.yml` - both workflows fail when a test file is not run by them.
4. Commit with a descriptive message: `feat: Add awesome feature`
5. Push and open a PR
6. Wait for review (usually < 24h)

### Commit Message Format

We use [Conventional Commits](https://www.conventionalcommits.org/):

- `feat:` - New feature
- `fix:` - Bug fix
- `docs:` - Documentation only
- `refactor:` - Code change that neither fixes a bug nor adds a feature
- `test:` - Adding tests
- `chore:` - Maintenance

## 🤝 Code of Conduct

Be nice. We're all here to learn and build cool stuff together.

## 💬 Need Help?

- **Discord**: Link in README
- **Issues**: Open a question issue
- **Discussions**: GitHub Discussions tab

## 🎉 Recognition

All contributors get:
- Listed in our README
- Our eternal gratitude
- Cool octopus vibes 🐙

---

*Happy coding! Let's build something awesome together.*
