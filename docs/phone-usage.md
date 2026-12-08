# Using ExpenseAI on your phone

The app is a normal website, so it works in any phone browser. Nothing to install.

## Open it and stay logged in

1. Open `https://<your-domain>` (for example `https://aiexpensemanager.duckdns.org`) and log in. A password manager makes this quick.
2. You stay logged in for 30 days on that browser. Logging out, clearing cookies, or changing the password logs you out sooner.
3. Add it to the home screen for one-tap access:
   - **iPhone (Safari):** Share, then "Add to Home Screen".
   - **Android (Chrome):** the three-dot menu, then "Add to Home screen" or "Install app".

## Daily use

- **Add Expense:** type it like in the chat, for example `4.80 Edeka milk` or `Lunch 12.50 yesterday`. Leave the date empty for today.
- **Scan Receipt:** the upload button normally offers "Take photo" on a phone. The result is shown in an editable table before it is saved.
- **Dashboard, History, Budgets, Trips, Recurring:** same as on the laptop; the tools drawer (the menu button) holds Trips, Recurring, Budgets, Import CSV, Scan Receipt, Backup and **Log out**.
- The pages were designed for a laptop screen. If a page is hard to use on the phone, note which one and the app can be adjusted.

## When things go differently

| What you see | What it means |
|---|---|
| Login page again | The session ended (30 days, password change, or logout); log in again |
| "Too many failed attempts" | Five wrong logins; wait 15 minutes |
| Expense saved but flagged | Gemini was unavailable, so a backup AI or built-in rules read your text. Open History and use **Re-check with Gemini** once it is back |
| Page does not load at all | The server may be down: check `https://<your-domain>/healthz`; see [security-and-operations.md](security-and-operations.md) |

Only add expenses on the server. Entering them in a laptop copy of the app creates a second database that nothing merges back.
