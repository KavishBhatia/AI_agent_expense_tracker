# ExpenseAI

A personal expense tracker with a conversational AI agent and a web dashboard. Log expenses by chatting naturally, import CSV history, scan receipts with Gemini Vision, and explore your spending through interactive charts. It runs on your laptop, or on a small server behind a login so you can add expenses from your phone anywhere.

## Features

| Page | What it does |
|------|-------------|
| **Dashboard** | KPI cards, daily/monthly trend, category donut, top merchants, heatmap. Click any bar to drill down into that day's transactions. Recurring expenses (rent, subscriptions…) are hidden by default so everyday spending stays readable; an "Include recurring expenses" switch shows them. |
| **Add Expense** | Chat with a Gemini-powered agent — "€9.49 at Edeka on 10/06" just works. Pick a date from the date picker or leave it blank for today. If Gemini is unavailable, a backup AI (Groq open models, optional) or built-in offline rules still understand the store, purpose, category and date; see [When Gemini is unavailable](#when-gemini-is-unavailable). |
| **Import CSV** | Upload a CSV (UTF-8 or a German Excel export, comma or semicolon separated), auto-detect date/cost/merchant columns (DD/MM/YYYY aware, amounts like 1.234,50), preview before committing, get per-row error detail on failures. Rows with an amount of zero or below, an invalid category or date are refused and listed as failed. **Re-categorise all** asks for confirmation, never writes "Miscellaneous" over real categories when Gemini fails, and leaves expenses you corrected after an offline save alone. |
| **Scan Receipt** | Upload a receipt photo — Gemini Vision extracts the merchant, total, and individual line items into an editable table before saving. |
| **History** | Search expenses by keyword (on a phone behind a magnifier icon), see per-category averages, edit entries, and delete with confirmation and undo. **Export CSV** is safe to open in Excel or Sheets (text that looks like a formula is quoted) and carries a BOM so German Excel shows umlauts and €. A notice offers to re-check expenses that were saved while Gemini was down. Expenses added by a recurring item carry a "recurring" badge, and a "Show" filter lists all, only recurring, or hides recurring. |
| **Trips** | Track expenses per trip in a separate database: add manually or import CSV, edit, and get duplicate detection plus a daily chart. Deleting a trip or a single trip expense shows an **Undo** toast, like the main expenses. Importing the same CSV again does not double the rows (duplicates are counted, so two identical purchases in one file are both kept); zero, negative and absurd amounts are skipped, with the reason shown. |
| **Budgets** | Set a monthly limit per category; the dashboard shows progress bars and alerts. |
| **Recurring** | Add fixed costs (rent, subscriptions, insurance) once; they are added automatically every week, month or year. Shows your normalised monthly cost of everything recurring next to this month's real spending. Pause, resume, edit or end an item any time; extending the end date of an ended item never back-fills the missed months. |
| **Backup** | Daily backup of both databases, locally and to Google Drive (see `scripts/`; on a server a nightly cron job runs it, see the [deploy guide](docs/deploy-oracle.md)). |
| **Apple Pay Shortcut** | An iOS Shortcut can add an expense right after an Apple Pay payment: `POST /api/expense` with its own token (not the login), see [docs/ios-shortcut.md](docs/ios-shortcut.md). Spending arrives as a positive amount; refunds are added or deleted by hand. |
| **Phone layout** | Every page works on a phone: History, Recurring and trip expenses become cards (all buttons reachable), the chat box fits the screen, filters sit in one row. Check on a real phone after a redeploy. |
| **Safety nets** | Nothing invalid is saved (amount must be above 0, date `YYYY-MM-DD`, known category in the chat and CSV paths; amounts are rounded to cents). The duplicate check ignores deleted expenses. A double click on Save (recurring item, trip, receipt) creates nothing twice. The Dashboard undo toast keeps up to 20 deletions, each for 10 seconds. |
| **Login** | Optional username and password for the whole app (every page and callback), with a lockout after repeated failures. Required when running online. |

## Tech stack

- **AI** — Google Gemini 2.5 Flash via [Google ADK](https://google.github.io/adk-docs/)
- **Frontend** — [Plotly Dash](https://dash.plotly.com/) + Dash Bootstrap Components
- **Charts** — Plotly
- **Database** — SQLite (auto-created on first run, no setup needed)
- **Data** — pandas
- **Login** — Flask signed session cookie, scrypt password hash (`werkzeug.security`)
- **Online** — Docker, gunicorn (one worker), Caddy for automatic HTTPS, security headers, a 25 MB request limit, log rotation and `TZ=Europe/Berlin`; `APP_ENV=production` is forced in `docker-compose.yml`, so the app can never start without a login

## Setup

```bash
# 1. Clone
git clone https://github.com/kavishbhatia/AI_agent_expense_tracker.git
cd AI_agent_expense_tracker

# 2. Install uv (if not already installed)
curl -LsSf https://astral.sh/uv/install.sh | sh

# 3. Install dependencies (creates .venv automatically)
uv sync --dev

# 4. API key
cp .env.example .env
# Open .env and set GOOGLE_API_KEY=your_key_here
```

Get a free Gemini API key at [aistudio.google.com](https://aistudio.google.com/). The app reads `.env` on start (real environment variables take precedence).

### When Gemini is unavailable

If the Gemini call fails (rate limit, outage, bad key), the Add Expense chat still saves your expense:

1. **Backup AI (optional):** set `GROQ_API_KEY` in `.env` (and optionally `GROQ_MODEL`, default `openai/gpt-oss-20b`, an open-weight model) and the chat message is sent to Groq to extract store, purpose, amount, category and date. **Privacy:** only the text you typed and today's date are sent, never your stored expenses, and only when Gemini has failed.
2. **Offline rules:** with no key, or if Groq fails too, built-in rules read messages like `€9.49 at Edeka for milk`, `Aldi for pink dress 12,50` or `bei Rewe 12,50`. Unusual phrasing falls back to category *Miscellaneous*.

Expenses saved this way are flagged (`source` = `chat_backup_ai` / `chat_offline`). When Gemini is back, open **History** and click **Re-check with Gemini**; only flagged expenses are re-categorised, and expenses you edited yourself are left alone. Duplicates are blocked while offline (the "add anyway" flow needs Gemini). Sub-items and spending questions need Gemini. CSV import and receipt scanning are unchanged.

## Run

```bash
uv run python app.py
```

Open [http://localhost:8050](http://localhost:8050). The server settings come from the environment: `HOST` (default `127.0.0.1`), `PORT` (default `8050`) and `APP_DEBUG=1` for Flask debug mode and auto-reload (off by default). `GET /healthz` returns `{"status": "ok"}` for uptime checks.

The SQLite databases (`expenses.db`, `trips.db`) are created automatically on first launch **in the project folder**, no matter which directory you start the app from. To keep them elsewhere, set `EXPENSE_DB_PATH` and/or `TRIPS_DB_PATH` (in `.env` or the environment); the backup script honours the same variables.

## Login

Set `APP_USERNAME`, `APP_PASSWORD_HASH` and `SECRET_KEY` in `.env` and every page and callback needs a login. Create the hash and a secret with `uv run python scripts/hash_password.py` (it asks for the password, which is never stored; keep the single quotes it prints around the values). Five wrong attempts lock that address out for 15 minutes. With `APP_ENV=production` the app refuses to start without these values. Without credentials (the default on your laptop) the app stays open as before. A **Log out** link is in the tools drawer. Do not set `APP_ENV=production` on the laptop: the Secure cookie would break login over plain `http://localhost`.

To change the password, make a new hash, replace `APP_PASSWORD_HASH` and restart; all sessions end.

## Running online

The repo has a `Dockerfile` (gunicorn, one worker, because the chat session and the recurring catch-up live in memory), a `docker-compose.yml` with Caddy for automatic HTTPS, and the data in a `./data` folder. On a Linux server run `mkdir -p data && sudo chown 1000:1000 data` before the first `docker compose up` (the container runs as uid 1000).

| Guide | Covers |
|---|---|
| [docs/deploy-oracle.md](docs/deploy-oracle.md) | Step by step: Oracle Always Free VM, free HTTPS name, `.env`, moving your data, nightly backups with Google Drive, restore, updates |
| [docs/security-and-operations.md](docs/security-and-operations.md) | What is protected and what is not, routine upkeep, what to do when something is wrong |
| [docs/phone-usage.md](docs/phone-usage.md) | Opening the app on a phone, home-screen shortcut, what the messages mean |
| [docs/ios-shortcut.md](docs/ios-shortcut.md) | Adding expenses automatically after Apple Pay with an iOS Shortcut (`POST /api/expense`, own token) |

Once the app runs online, add expenses there only; a second copy on the laptop would drift apart.

## Project structure

```
AI_agent_expense_tracker/
├── app.py                          # Dash entry point (login and /healthz hooks)
├── pyproject.toml
├── uv.lock
├── .env.example
├── Dockerfile / docker-compose.yml / Caddyfile   # container, HTTPS proxy, data volume
├── assets/custom.css               # theme (teal) and the phone layouts
├── docs/                           # deploy guide, security and operations, phone usage, iOS Shortcut
├── pages/                          # Dash multi-page UI
│   ├── dashboard.py
│   ├── add_expense.py
│   ├── history.py
│   ├── import_csv.py
│   ├── scan_receipt.py
│   ├── budgets.py
│   ├── recurring.py
│   ├── backup.py
│   ├── trips.py
│   └── trip_detail.py
├── expense_tracker_agent/          # Backend package
│   ├── agent.py                    # ADK root agent
│   ├── tools.py                    # Agent tools (add, list, calculate…)
│   ├── auth.py                     # Login: config, guard, lockout, /login and /logout
│   ├── config.py                   # HOST / PORT / APP_DEBUG
│   ├── shortcut.py                 # POST /api/expense for the Apple Pay Shortcut (Bearer token)
│   ├── csv_io.py                   # CSV decoding, amount parsing, spreadsheet-safe cells
│   ├── dates.py                    # CSV date parsing
│   ├── double_submit.py            # "saved a moment ago" check for double clicks
│   ├── paths.py                    # Database and backup locations (env overrides)
│   ├── db.py                       # SQLite layer (expenses.db)
│   ├── recurring.py                # Recurring expenses: schedule, catch-up, monthly cost
│   ├── trip_db.py                  # SQLite layer (trips.db)
│   ├── categoriser.py              # Rule-based + Gemini categorisation
│   ├── offline_rules.py            # No-network parsing: store, purpose, amount, date, category
│   ├── backup_llm.py               # Groq (open models) extraction when Gemini is down (optional)
│   ├── fallback.py                 # Backup AI -> offline rules -> save and flag
│   ├── receipt_scanner.py          # Gemini Vision receipt parsing
│   ├── charts.py                   # Plotly figure builders
│   └── agent_bridge.py             # Sync bridge from Dash → async ADK
├── scripts/                        # Backup script, schedule installers, hash_password.py, make_token.py
├── specs/                          # Plan, spec, data model, tool contracts
└── tests/
    ├── test_db.py
    ├── test_trip_db.py
    ├── test_charts.py
    ├── test_tools.py
    ├── test_agent.py
    ├── test_agent_bridge.py
    ├── test_history.py
    ├── test_fallback_parser.py
    ├── test_categoriser.py
    ├── test_offline_rules.py
    ├── test_backup_llm.py
    ├── test_fallback.py
    ├── test_history_recheck.py
    ├── test_recurring.py
    ├── test_pages_recurring.py
    ├── test_backup_script.py
    ├── test_auth.py
    ├── test_prod_config.py
    ├── test_paths.py
    ├── test_shortcut_api.py        # Apple Pay endpoint
    ├── test_input_safety.py        # validation, duplicate checks, safe re-categorise
    ├── test_double_submit_and_undo.py
    ├── test_export_and_trip_import_safety.py
    ├── test_deploy_hardening.py    # compose and Caddyfile settings
    ├── test_mobile_*.py            # phone layouts (CSS and markup)
    ├── test_pages_*.py             # Dash page callbacks (budgets, trips, dashboard, history, import, scan…)
    └── test_receipt_scanner.py
```

## Running tests

The test suite uses temporary databases, so running it never touches your real `expenses.db` / `trips.db`.

```bash
uv run pytest tests/ -v
```
