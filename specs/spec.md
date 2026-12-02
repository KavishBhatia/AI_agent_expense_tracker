# Feature Spec: ExpenseAI

**Last refreshed**: 2026-11-23 (the original 2026-06-03 CSV-era spec is in git history)

## Overview

A local, single-user expense tracker with two ways in: a conversational Gemini agent and a Dash web UI. Expenses are stored in SQLite and explored through charts, history, budgets and trips.

## Requirements

### R1 — Persistence
- Expenses are stored in `expenses.db` (SQLite); trips in `trips.db`.
- Databases are created automatically on first run; schema changes are applied by idempotent migrations in `init_db()`.
- Main expenses are soft-deleted (`deleted` flag) so deletes can be undone. On every app startup, `app.py` attempts to import a legacy `expenses.csv`; archive it after verifying migration to avoid reimporting rows, especially those without a merchant.

### R2 — Conversational entry and auto-categorisation
- The agent (Gemini 2.5 Flash via Google ADK) turns free-form input such as "€9.49 at Edeka on 10/06" into amount, merchant, description, category and date.
- Categories come from a fixed list of 16 (`CATEGORIES` in `expense_tracker_agent/tools.py`), including Groceries, Food & Dining, Commute, Housing & Utilities and Miscellaneous. The agent infers the category and never asks for it.
- Relative dates ("yesterday") resolve against today's date, which is injected into the agent instruction on every request.
- Known merchants are normalised to a canonical name (`normalize_merchant` in `db.py`).
- Sub-items can be attached to a parent expense (`expense_items`).

### R3 — Duplicate protection
- `add_expense` warns without saving when the same date + merchant + amount already exists. `force_add_expense` saves after the user confirms.
- Trip expenses have their own duplicate detection.

### R4 — Bulk input
- **CSV import**: the main `/import` page accepts UTF-8, comma-separated files, auto-detects date/cost/merchant columns (DD/MM/YYYY aware; ISO year-first dates are read as year-month-day, via `parse_csv_date` in `dates.py`, which the trip importer also uses), shows a preview, reports per-row errors, and skips duplicates when a non-empty merchant matches. Categories come from `categoriser.py` (rules first, Gemini fallback in chunks of 50). Delimiter detection and a Latin-1 encoding fallback are available in the trip importer only.
- **Receipt scan**: Gemini Vision extracts merchant, total and line items into an editable table. The date is confirmed before saving (dates older than 30 days are flagged), and API errors surface as a message in the UI.

### R5 — Review and edit
- **Dashboard**: KPI cards, monthly trend, category donut, weekly bars, top merchants, weekly groceries trend, heatmap, and click-through drill-down: clicking a bar in the daily view lists that day, clicking a point in the monthly view (Last 3 Months, All Time) lists the whole month with dates.
- **History**: keyword search, per-category averages, edit, delete with confirm and undo.

### R6 — Budgets
- Monthly limit per category (`budgets` table), set with sliders; the dashboard shows progress bars and alerts.

### R7 — Trips
- Separate expense lists per trip (`trips.db`): manual add, CSV import, edit, delete, duplicate detection, daily chart.

### R8 — Backup
- `scripts/backup_db.py` backs up both databases locally and to Google Drive (OAuth); a macOS schedule can be installed or removed with the scripts in `scripts/`.

### R9 — Chat fallback when Gemini is unavailable
- If the Gemini agent call fails, the chat still saves the expense, trying in order: the backup AI (Groq open models, only if `GROQ_API_KEY` is set), then built-in offline rules (`offline_rules.py`).
- Both extract store, purpose (description), amount, date and category. Category comes from what was bought first, then from the store; keywords match whole words only.
- Only the user's chat text and today's date are sent to Groq, never stored expenses. If the backup AI fails, the chat reply says why (e.g. HTTP 429 rate limit) before using the offline rules.
- Offline duplicates (same date + merchant + amount) are not saved. Sub-items and queries stay Gemini-only.
- Saved rows get `source` = `chat_backup_ai` or `chat_offline`. History shows a notice with a **Re-check with Gemini** button that re-categorises only those rows and sets `source` to `ai_chat`. Gemini decides from the description (merchant rules are skipped, so a store rule never overrides what was bought), and it runs in strict mode: if Gemini fails, or returns an unknown category, nothing changes and the user is told the re-check could not be done. Editing a flagged expense by hand sets `source` to `chat_reviewed`, so a re-check never overwrites it.

### R10 — Recurring expenses
- A **Recurring** page (tools drawer) manages fixed costs: amount, description, optional merchant, category, frequency (weekly, monthly, yearly), start date and optional end date. Items can be edited, paused, resumed and deleted.
- Expenses are added automatically when they fall due (`source` = `recurring`, linked by `recurring_id`). A catch-up runs at app start and before the first request of each day, so occurrences that fell due while the app was closed are added once and never duplicated; a deleted occurrence is never regenerated.
- **No back-fill:** a start date in the past is not back-filled; the first expense is the next due date on or after the day the item is created, edited (schedule change) or resumed.
- Monthly items follow their anchor day and clamp in shorter months (31st becomes 28/29/30 without drifting); yearly 29 Feb becomes 28 Feb in normal years.
- Deleting an item stops future expenses but keeps those already added. Editing amount, description or category only affects future occurrences.
- The **dashboard hides recurring expenses by default** (KPI cards, every chart and the click-through drill-down), so a rent payment does not dwarf the everyday bars; an "Include recurring expenses" switch (off by default) shows them. Budget progress bars always count recurring spending, and History, the Recurring page and the chat tools always show everything.
- The page shows the normalised monthly cost of all active items (weekly x 52/12, yearly / 12) next to this month's real spending across all expenses and the part of it that came from recurring items.

## Constraints
- Local-only, single-user, personal scale (hundreds to low thousands of rows).
- Python >=3.11, managed with `uv`; `GOOGLE_API_KEY` is required for the agent, categoriser fallback and receipt scan; `GROQ_API_KEY` is optional (backup AI). `.env` is loaded by `app.py`.

## Out of Scope
- Multi-user accounts, cloud-hosted storage, mobile apps, bank-feed integration.
