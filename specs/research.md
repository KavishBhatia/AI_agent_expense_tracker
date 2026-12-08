# Research: Design Decisions

Current decisions behind the app. The original CSV-era research (stdlib `csv` persistence, integer ids from row count) is in git history; it was superseded when the app moved to SQLite (see `docs/superpowers/specs/2026-06-13-expense-tracker-v2-design.md`).

## 1. Storage

**Decision**: SQLite via the stdlib `sqlite3` module, one file for expenses (`expenses.db`) and one for trips (`trips.db`).

**Rationale**: Zero extra dependencies, queryable for dashboards, history search and budgets, soft delete and migrations are straightforward. Fine at personal scale.

**Trade-offs**: DB paths are anchored to the project folder (override with `EXPENSE_DB_PATH` / `TRIPS_DB_PATH`), so starting the app from another folder can no longer create a second, empty database. Migrations still run on every start with no version table; that is a deliberate choice, because they are idempotent and cheap and also self-heal data (for example new merchant spellings are normalised on start). A version table would stop that unless each fix became a numbered migration.

## 2. Categorisation

**Decision**: Three layers.
1. The agent infers the category from its instruction, with no extra API call.
2. `categoriser.py` applies rule-based merchant matching for CSV import.
3. Anything unmatched goes to Gemini in chunks of 50.

**Rationale**: Rules are cheap and deterministic for known merchants; Gemini covers the long tail. The fixed list of 16 categories keeps output consistent (see `docs/superpowers/specs/2026-06-22-categoriser-improvements.md`).

## 3. Natural-language parsing

**Decision**: Rely on Gemini via the system prompt, with no NLP library. Today's date is injected into the instruction on every request (an ADK `InstructionProvider`, `_instruction_provider` in `agent.py`), so relative dates stay correct in a long-running process.

### Fallback when Gemini is unavailable

**Decision**: Chain Gemini agent -> Groq extraction (optional) -> offline rules, for the chat only.

**Rationale**: Extraction only (one JSON call, then we save it ourselves) is small, testable and cheap; running the whole tool-calling agent on another provider would need an extra dependency (LiteLLM) and much more surface. Groq (open-weight models, default `openai/gpt-oss-20b`, configurable with `GROQ_MODEL`) is called over its OpenAI-style HTTPS API with `httpx` (no SDK); an earlier attempt with Mistral was dropped because the free account had a 0 requests-per-minute chat limit. Failures come back as a short, safe reason (HTTP status, timeout, unusable reply) that the chat shows, so it is clear why the offline rules were used. Offline rules mean the app works with no key and no network. Saved rows are flagged by `source` so Gemini can re-check them later, in strict mode so a second failure can never overwrite good data with *Miscellaneous*.

**Trade-offs**: Offline duplicates are blocked rather than confirmable; the backup model's reply is validated (amount > 0, known category, plausible date); the rules cannot understand unusual phrasing and then use *Miscellaneous*.

## 4. Merchant normalisation

**Decision**: `normalize_merchant` in `db.py` maps variants to canonical names. Startup migrations fix historical rows, including rows where the agent stored "[Store] for [item]" as the description.

## 5. Duplicate detection

**Decision**: Same date + merchant + amount counts as a duplicate. `add_expense` warns without saving; `force_add_expense` saves after the user confirms. Trips have their own check.

## 6. Receipt scanning

**Decision**: Gemini Vision returns structured `ReceiptData`; the UI makes it editable and requires date confirmation, because dates older than 30 days are usually misreads. API failures (including `API_KEY_INVALID` 400s and transport errors) are shown in the UI.

## 7. UI stack

**Decision**: Plotly Dash with Dash Bootstrap Components, multi-page, plus an `agent_bridge` that wraps the async ADK runner behind a sync `chat()` call on a background event loop.

## 8. Backup

**Decision**: A standalone script copies both databases locally and to Google Drive via OAuth, run daily by a macOS schedule installed with `scripts/install_backup_schedule.sh`.

## 9. Recurring expenses

**Decisions**:
- **Anchor-based schedule.** Every occurrence is computed from the start date, never by adding to the previous date, so a monthly item on the 31st goes Jan 31 -> Feb 28 -> Mar 31 instead of drifting to the 28th.
- **Catch-up, once per day.** The app is not a daemon, so due expenses are generated at start and before the first request of each day (`server.before_request` + an in-memory "last run" date). This also covers a long-running app passing midnight and runs before any page callback, so there is no render/generate race.
- **Idempotent by construction.** A partial unique index on `(recurring_id, date)` plus `INSERT OR IGNORE`; a soft-deleted occurrence keeps its slot and is never regenerated.
- **No back-fill** for past start dates, edits that change the schedule, or resuming after a pause: the first expense is the next due date on or after today. Overdue occurrences of an unchanged schedule are still caught up.
- **Hidden on the dashboard by default.** One large fixed payment on a single day dwarfs the everyday bars, so the dashboard filters `source = 'recurring'` out via `fetch_expenses(include_recurring=False)` behind a switch (default off). The filter is an opt-in parameter, so History, budgets and the chat tools keep seeing every expense. Budget bars deliberately count recurring spending: a rent payment should use up the Housing budget.
- **Monthly cost is normalised** (weekly x 52/12, yearly / 12) and shown next to the real spending of the current month, because the two answer different questions (what my commitments cost vs. what I actually spent).

## 10. Login

**Decisions**:
- **One flat guard, closed by default.** A `before_request` hook refuses everything except a short allowlist (`/login`, `/logout`, `/healthz`), so new pages, Dash internals (`/_dash-*`, `/_reload-hash`, `/_favicon.ico`) and static assets are protected automatically. Paths starting with `/_` and non-GET requests get 401 JSON; other requests redirect to `/login?next=...`. It is installed before the recurring catch-up hook, so a visitor who is not logged in never causes a database write.
- **No new dependency.** Flask's signed session cookie and `werkzeug.security` password hashes (scrypt) are already installed with Flask.
- **Sessions are tied to the credentials.** The cookie carries a fingerprint of username + password hash, so changing the password logs every device out.
- **Lockout per visitor address**, in memory (one worker by design). Behind Caddy the real address is read from `X-Forwarded-For` through `ProxyFix(x_for=1)`, only in production: outside production a client-supplied header could otherwise be used to dodge the lockout. Without this, every visitor would share the proxy's address and an attacker could lock you out.
- **Fails closed.** Production without credentials or `SECRET_KEY` does not start; a plain-text password where a hash belongs is rejected. A partial configuration is an error even locally.
- **`next` redirect** accepts only local paths (no scheme, host, `//`, backslash or control characters).

## 11. Hosting

**Decisions**:
- **A small always-on VM with a real disk (Oracle Always Free), not a sleeping or ephemeral-disk host.** The data is two SQLite files, so the host needs a disk that survives restarts. Free "web service" tiers that wipe the disk on restart or sleep when idle would need continuous database replication to outside storage and make a phone shortcut wait for a cold start. The VM costs nothing and needs only Docker; the same steps work on any Linux server.
- **One gunicorn worker with threads.** The chat session and the recurring catch-up guard live in memory, so several workers would each have their own copy.
- **Caddy for HTTPS.** Certificates are requested and renewed automatically; only ports 80 and 443 are published.
- **Backups reuse the existing script.** Its locations are env-configurable (`EXPENSE_BACKUP_DIR`, `EXPENSE_BACKUP_LOG`, `EXPENSE_CONFIG_DIR`) with Linux defaults, the data folder holds backups and the Google Drive token, and a host cron runs it through `docker compose exec`. Google Drive keeps the off-server copy, with the narrow `drive.file` scope.
