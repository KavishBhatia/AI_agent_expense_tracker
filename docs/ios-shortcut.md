# Add expenses from Apple Pay with an iOS Shortcut

After a payment, an iPhone Shortcut sends the amount and the merchant to the app, which saves it like a chat message ("4.80 Edeka"). The Shortcuts steps below come from how the app works; I have not run them on a phone, so menu names may differ a little on your iOS version.

## 1. Create the token (once)

On the laptop:

```bash
uv run python scripts/make_token.py
```

It prints one line, `API_TOKEN='...'`. Paste it into the **server's** `.env` with the server's editor (not into chat or git), then:

```bash
cd ~/AI_agent_expense_tracker
git pull && docker compose up -d --build
```

The token is separate from your login. It works only for `POST /api/expense` and opens nothing else; the login cookie does not work there either. Five wrong tokens from one address block it for 15 minutes. Without `API_TOKEN` the endpoint answers 404.

## 2. Test with curl first

```bash
curl -s -X POST https://<your-domain>/api/expense \
  -H "Authorization: Bearer <your token>" -H "Content-Type: application/json" \
  -d '{"text": "4.80 Edeka milk"}'
```

Answer: `{"status": "added", "message": "..."}`. Optional `"date": "2026-12-01"` (default: today). Statuses:

| status | HTTP | Meaning |
|---|---|---|
| `added` | 200 | Saved. If Gemini was down the row is flagged; use **Re-check with Gemini** on History later |
| `duplicate` | 200 | Same date, merchant and amount already exist; nothing saved (a Shortcut that fires twice does not double count) |
| `error` | 400 / 422 | Bad input or the text could not be understood; nothing saved |
| unauthorized | 401 | Missing or wrong token |
| too many attempts | 429 | Locked for 15 minutes |

Saved rows show source `apple_pay` (or the fallback source when Gemini was down).

## 3. Build the Shortcut

In the Shortcuts app: **Automation** tab, **+**, **Transaction** (Wallet), pick your cards, then:

1. Set it to **Run Immediately** (not "Ask Before Running"), notifications on.
2. Add the action **Get Contents of URL**:
   - URL: `https://<your-domain>/api/expense`
   - Method: **POST**
   - Headers: `Authorization` = `Bearer <your token>`
   - Request Body: **JSON**, one text field `text` built from the transaction: the **Amount** and the **Merchant** from the Shortcut Input (for example the text `Amount Merchant`). Currency is read as euros.
3. Add **Show Notification** with the response (`message`) so you see what was saved.

To add an expense by hand, make a normal Shortcut with **Ask for Input** (text) feeding the same action.

## Notes

- Keep the token out of screenshots and shared Shortcuts. If it leaks: make a new one, replace it in `.env`, `docker compose up -d`, and update the Shortcut.
- The server must be up, and the phone needs a connection. If the call fails, the expense is not saved; add it in the app.
- The request is answered within about 30 seconds (Gemini waits at most 25 s before the backup AI / rules take over).
