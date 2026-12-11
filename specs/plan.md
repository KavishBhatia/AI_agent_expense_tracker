# Implementation Plan: Expense Tracker

**Last refreshed**: 2026-12-08 (rewritten to match the current app; the original CSV-era plan is in git history)

## Summary

A personal expense tracker: a Dash multi-page web app plus a Google ADK chat agent (Gemini 2.5 Flash) that records expenses from natural language. Data lives in local SQLite databases. Extras include CSV import, receipt scanning (Gemini Vision), monthly budgets, per-trip expense tracking, charts, and daily backups to Google Drive.

## Technical Context

- **Language**: Python >=3.11, managed with `uv` (`uv.lock`), hatchling build
- **Dependencies**: `google-adk==2.3.0`, `google-generativeai`, `pydantic`, `dash>=2.14`, `dash-bootstrap-components>=1.5`, `plotly>=5.18`, `pandas>=2`, `google-auth-oauthlib` and `google-api-python-client` (Drive backup only), `gunicorn` (production server in the container)
- **Dev**: `pytest>=8` (tests are `unittest`-style classes run under pytest)
- **Model**: Gemini 2.5 Flash, used by the agent, the categoriser fallback and the receipt scanner; optional Groq (open-weight `openai/gpt-oss-20b`, OpenAI-style HTTPS API via `httpx`) as backup extraction when Gemini fails
- **Setup**: `uv sync --dev`; copy `.env.example` to `.env` and set `GOOGLE_API_KEY`
- **Run**: `uv run python app.py` (http://localhost:8050); settings `HOST`/`PORT`/`APP_DEBUG` (`expense_tracker_agent/config.py`), `GET /healthz`, container via `Dockerfile` + `docker-compose.yml` + `Caddyfile` (one gunicorn worker, data in `/data`)
- **Test**: `uv run pytest tests/ -v`
- **Constraints**: single-user (optional login, can run online), personal scale

## Project Structure

```text
app.py                         # Dash shell: navbar, tools drawer, global stores, undo toast
assets/custom.css
Dockerfile, docker-compose.yml, Caddyfile  # container, gunicorn (1 worker), Caddy HTTPS, ./data volume
pages/
├── dashboard.py               # KPI cards, charts, day drill-down, budget progress; "Include recurring" switch (off by default)
├── add_expense.py             # chat UI over agent_bridge, date picker
├── history.py                 # search, per-category averages, edit, delete + undo, recurring badge and filter
├── import_csv.py              # CSV upload, column auto-detect, preview
├── scan_receipt.py            # receipt scan -> editable table -> save
├── budgets.py                 # monthly budget sliders per category
├── recurring.py               # recurring items: summary cards, table, add/edit/pause/delete
├── backup.py                  # backup page
├── trips.py                   # trip list / create / delete
└── trip_detail.py             # trip expenses: add, import, edit, delete, duplicate detection
expense_tracker_agent/
├── agent.py                   # ADK root agent, _build_instruction(today)
├── agent_bridge.py            # sync chat() wrapper over the async ADK runner
├── tools.py                   # agent tools + CATEGORIES
├── categoriser.py             # rule-based merchant match, Gemini fallback
├── receipt_scanner.py         # Gemini Vision parse, date normalisation, API error handling
├── charts.py                  # KPI stats and Plotly figure builders
├── db.py                      # expenses.db access, migrations, merchant normalisation
├── auth.py                    # login: config, guard, lockout, /login and /logout
├── recurring.py               # recurring schedule math, catch-up generation, monthly cost summary
├── config.py                  # HOST / PORT / APP_DEBUG
├── paths.py                   # database locations: project folder, EXPENSE_DB_PATH / TRIPS_DB_PATH overrides
├── dates.py                   # parse_csv_date: ISO read year-first, other formats day-first
├── csv_io.py                  # CSV decoding (UTF-8/cp1252/Latin-1), delimiter sniffing, parse_amount
├── offline_rules.py           # no-network parser + infer_category (whole-word keywords)
├── backup_llm.py              # Groq extraction (httpx) when Gemini is down; returns a reason on failure, never raises
├── fallback.py                # save_offline: backup AI -> offline rules -> duplicate check -> save + flag
└── trip_db.py                 # trips.db access
scripts/
├── backup_db.py               # local + Google Drive backup (--auth, --local); EXPENSE_BACKUP_DIR/_LOG, EXPENSE_CONFIG_DIR overrides
├── hash_password.py           # APP_PASSWORD_HASH + SECRET_KEY for .env
└── install_backup_schedule.sh / uninstall_backup_schedule.sh
tests/                         # test_db, test_tools, test_trip_db, test_receipt_scanner,
                               # test_agent, test_agent_bridge, test_history, test_charts,
                               # test_fallback_parser, test_categoriser, test_dates, test_offline_rules,
                               # test_backup_llm, test_fallback, test_db_sources, test_history_recheck, test_csv_io,
                               # test_recurring, test_pages_recurring
docs/deploy-oracle.md             # server guide: Oracle VM, HTTPS, data move, backups, restore, updates
docs/security-and-operations.md   # protection, limits, routine upkeep
docs/phone-usage.md               # using the app from a phone
docs/ios-shortcut.md              # Apple Pay Shortcut setup
docs/archive/{specs,plans}/       # early design docs (v2, history page, categoriser, trips)
docs/images/                      # screenshots shown in the README
docs/linkedin/                    # LinkedIn drafts and images (local only, ignored by git)
```

## Data Model

Both databases are SQLite files in the project folder (`expenses.db`, `trips.db`; both gitignored), or wherever `EXPENSE_DB_PATH` / `TRIPS_DB_PATH` point.

**`expenses.db`**
- `expenses`: id, amount, merchant, category, description, date, timestamp, source (default `manual`; also `ai_chat`, `csv_import`, `receipt_scan`, and `chat_offline` / `chat_backup_ai` for expenses saved without Gemini, then `ai_chat` or `chat_reviewed` once re-checked or hand-edited), deleted (soft delete)
- `expense_items`: line items, `parent_id` -> `expenses`
- `budgets`: category (PK), monthly_limit
- `recurring_expenses`: fixed costs with a frequency and anchor date; generated rows are `expenses` with `source='recurring'` and `recurring_id` (unique per item and date)
- `init_db()` runs idempotent migrations on every start (add `deleted`, rename Transport -> Commute, normalise merchant casing, back-fill mis-parsed descriptions, import a legacy `expenses.csv`)

**`trips.db`**
- `trips`: id, name, created_at
- `trip_expenses`: id, trip_id (`ON DELETE CASCADE`), amount, merchant, category, description, date, deleted (soft delete with undo, also on `trips`)

## Agent Tools (`tools.py`)

`add_expense` (with duplicate detection), `force_add_expense`, `add_expense_item`, `list_expense_items`, `find_parent_expense_id`, `import_csv_row`, `calculate_total_spending`, `get_spending_by_category`, `list_recent_expenses`.

## Shipped

- CSV-based agent evolved into a Dash app on SQLite (v2), with six-plus charts and sub-expense line items
- History page: search, edit, delete with confirm and undo
- Budgets with progress bars and alerts on the dashboard
- Trips: separate DB, list/detail pages, CSV import, edit, duplicate detection
- CSV import hardening: delimiter/encoding detection, header fallbacks, per-row errors
- Chat duplicate-expense detection with force-add
- Merchant normalisation and recognition (Action, Tedi, Woolworth, Amazon, Rossmann, Kaufland)
- Receipt scan: date confirmation, API error handling (`API_KEY_INVALID`, transport failures)
- Daily backup of both DBs, local and Google Drive

## Backlog / Known Gaps

**Test coverage**
- Page callbacks are tested by calling them directly; Dash wiring (callback registration, layouts) and browser behaviour are not covered
- Several bugs found by these tests are listed in `tasks.md` under "Bugs found by the new tests"

**Documentation**
- `specs/` and `README.md` were refreshed on 2026-11-23 to match the current app; keep them in sync when features change (see `tasks.md`)

**Design inconsistencies**
- Migrations run on every start with no schema version table (deliberate for now: they are idempotent, cheap and self-healing; see `research.md`)
