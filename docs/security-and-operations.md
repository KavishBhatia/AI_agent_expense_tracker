# Security and operations

What protects the online app, what does not, and what to do now and then.

## What is protected, and how

| Layer | What it does |
|---|---|
| **Login** | Every page, every Dash callback (`/_dash-*`) and every asset needs a login; only `/login`, `/logout` and `/healthz` are open. Callback requests without a login get 401, pages redirect to the login page |
| **Password** | Only a scrypt hash is stored (`APP_PASSWORD_HASH`), never the password. Wrong user and wrong password give the same answer |
| **Lockout** | Five failed logins from one address block that address for 15 minutes (kept in memory, so a restart clears it). Behind Caddy the visitor's real address is used |
| **Session cookie** | Signed with `SECRET_KEY`, HttpOnly, SameSite=Lax, Secure in production, valid 30 days. Changing the username or password ends all sessions |
| **HTTPS** | Caddy gets and renews the certificate automatically; plain HTTP is redirected. Only ports 80 and 443 are published, the app port 8050 is not reachable from outside |
| **SSH** | Key only (password login is off), and a key used only for this server. Port 22 is open to the internet unless you limit it to your own IP in the security list |
| **Secrets** | In the server's `.env` (`chmod 600`) and `data/config`; both are kept out of git and out of the Docker image (`.gitignore`, `.dockerignore`) |
| **Fail closed** | In production the app refuses to start without the login settings |

## What it does not do

- **One user only.** There are no accounts or roles, and no two-factor login. Use a long password.
- **The chat session is shared.** The agent keeps one in-memory conversation, so every browser logged in as you sees the same one. A restart clears it.
- **Your data goes to AI providers.** Chat text and receipt photos are sent to Google Gemini. Stored expense descriptions and merchants are also sent for History re-checks, and chat tools can send saved expense details and spending summaries. Groq receives the text of a chat message only when Gemini fails and `GROQ_API_KEY` is set.
- **Backups contain everything.** The Google Drive copy is your whole database, so protect that Google account with two-factor login.
- **The databases are plain SQLite files** on the server's disk. Anyone with access to the server can read them. Oracle's disk encryption (as I understand it, on by default for boot volumes; not verified) protects the disk, not a logged-in server.
- **No alerting.** Nothing tells you when a backup fails or the server is down unless you look (see the routine below).

## Routine

| When | What |
|---|---|
| After first setup | Restore a backup once on purpose (deploy guide, section 8) |
| Every few days at first, then monthly | `tail ~/backup-cron.log`, `ls ~/AI_agent_expense_tracker/data/backups` (a fresh dated file every day), and the Backup page |
| Monthly | `sudo apt-get update && sudo apt-get -y upgrade` on the server; then `git pull && docker compose up -d --build` for app updates; `docker compose pull caddy && docker compose up -d` for Caddy |
| Monthly | Oracle console: Cost Analysis shows no charges; keep the small budget alert |
| When a key may have leaked | Rotate it at the provider, edit `.env`, `docker compose up -d` |
| New password | Deploy guide, section 10 |
| Uptime | Optional: a free monitor on `https://<your-domain>/healthz` |

Oracle may reclaim Always Free instances that sit idle for a long time (I could not confirm the rule). The nightly job and your own use keep it active, and the Drive backups let you rebuild elsewhere with the same guide.

## If something is wrong

- **Cannot log in:** wait 15 minutes if you hit the lockout, or `docker compose restart app`. Forgotten password: make a new hash, see section 10 of the deploy guide.
- **Suspect someone has the password:** change it, and change `SECRET_KEY` too (both end all sessions). Check `docker compose logs app` for unfamiliar activity.
- **Server lost:** create a new VM with the deploy guide, restore the latest backup from Google Drive (`ExpenseTrackerBackups`), point the DuckDNS name at the new IP.
