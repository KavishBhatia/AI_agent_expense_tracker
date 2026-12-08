# Quickstart

## Prerequisites

```bash
uv sync --dev
cp .env.example .env        # then set GOOGLE_API_KEY (and optionally GROQ_API_KEY) in .env
```

A free Gemini key is available at https://aistudio.google.com/. `GROQ_API_KEY` (https://console.groq.com/keys) is optional: it enables the backup AI used when Gemini is unavailable; without it the app uses built-in offline rules.

## Run the app

```bash
uv run python app.py
```

Open http://localhost:8050. `expenses.db` and `trips.db` are created on first launch in the project folder (set `EXPENSE_DB_PATH` / `TRIPS_DB_PATH` to move them). Stop the foreground server with Ctrl+C. On macOS, double-click `expense_start.command` to start the app in the background and `expense_stop.command` to stop it (both use `.expense_tracker.pid` in the project root). The stop script also closes the Terminal windows used to start and stop the app (Terminal.app only); the first time, macOS may ask to let Terminal control Terminal, so allow it.

## Pages

| Path | Page |
|------|------|
| `/` | Dashboard |
| `/add` | Add Expense (chat) |
| `/history` | History |
| `/trips`, `/trip` | Trips |
| `/budgets` | Budgets |
| `/recurring` | Recurring expenses |
| `/import` | Import CSV |
| `/scan` | Scan Receipt |
| `/backup` | Backup |
| `/login`, `/logout` | Login (only when credentials are configured) |
| `/healthz` | Health check, always open |

## Example chat (Add Expense)

```
You:   €9.49 at Edeka on 10/06
Agent: Added expense #... Edeka €9.49 [Groceries] on 2026-06-10

You:   Lunch at McDonald's was 12.50 yesterday
Agent: Added expense #... McDonald's €12.50 [Food & Dining] on <yesterday>

You:   How much have I spent total?
Agent: Total spending: €...

You:   Show spending by category
You:   List my last 3 expenses
```

Adding the same date + merchant + amount again returns a duplicate warning; reply "add anyway" to save it.

## Backups

```bash
uv run python scripts/backup_db.py --auth    # one-time Google Drive OAuth
uv run python scripts/backup_db.py --local   # local backup only
scripts/install_backup_schedule.sh           # install the daily schedule (macOS)
```

## Login and running online

```bash
uv run python scripts/hash_password.py   # prints APP_PASSWORD_HASH and SECRET_KEY for .env (keep the single quotes)
```

With `APP_USERNAME`, `APP_PASSWORD_HASH` and `SECRET_KEY` in `.env` every page needs a login; without them the app is open (laptop). `APP_ENV=production` makes the login mandatory, so use it on the server only. Full server setup: `docs/deploy-oracle.md`; upkeep and limits: `docs/security-and-operations.md`; phone: `docs/phone-usage.md`.

On the server the nightly backup is a cron job that runs `scripts/backup_db.py` inside the container; see the deploy guide, section 7.

## Run tests

```bash
uv run pytest tests/ -v
```
