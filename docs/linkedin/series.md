# ExpenseAI: LinkedIn series (4 posts)

Post one every 2–3 days. Each post stands alone, and each ends with a hook into the next.
Bracketed items are for you to fill in. Screenshots and diagrams are marked where they go.

---

## Post 1: The story

**Last month I realised I had no idea where my money was going.** [Swap in your real moment, e.g. "I opened my banking app and couldn't explain half of last month."]

I tried the usual expense apps. Either they wanted a monthly subscription to show me my own spending, or they made me fill in five fields every time I bought a coffee. So I stopped logging. Of course.

So I built my own. And somewhere along the way it did something I didn't expect. 👀

Now I type this into a box:

**"12.50 Edeka"**

…and it logs the date, the merchant and the category: groceries.

The part that surprised me came when I switched the AI off. I'll explain why it kept working in part 2.

What it does today:
💬 Chat to log an expense
📸 Snap a receipt and it reads the line items
🔁 Subscriptions post themselves
✈️ A separate ledger for each trip
↩️ A 10-second undo when I delete something by mistake

It runs on a free server, behind a login, and I use it from my phone every day.

Over the next few posts I'll share how it works, what broke, and what I'd do differently. Part 2: what happens when the AI goes down mid-expense. 👇

[screenshot: chat adding an expense]

#BuildInPublic #AI #Python #SideProject

---

## Post 2: The fallback chain

**My AI went down while I was logging a coffee. The app didn't notice.**

In part 1 I said I switched the AI off and the app still worked. Here's why.

Most AI demos break the moment the model does. I'd just told myself I'd log every expense, so I couldn't have a tracker that stops when an API has a bad day. I built a three-layer safety net:

1️⃣ **Gemini** (via Google ADK) reads the message and fills in the expense.
2️⃣ If Gemini is down or rate-limited, **Groq** takes over.
3️⃣ If that fails too, a plain **rule-based parser** handles it offline.

Rows saved by the fallback are flagged, so when Gemini is back I can hit "re-check" and upgrade them.

My lesson: **a good fallback beats a perfect model.** The AI is the best case, and the app has to work in every other case too.

Next up: the boring stack that runs all of this for €0. 👇

[diagram: Chat → Gemini → Groq → Offline rules → SQLite]

#GenAI #GoogleADK #Gemini #SoftwareEngineering

---

## Post 3: Architecture and deployment

**The whole app runs on a free server. Here's the stack, and why it's deliberately boring.**

After the fallback chain, I wanted the rest of the system to be something I could fully understand on a bad day.

🖥️ **UI:** Python + Dash (Flask underneath), mobile-first. On a phone, tables turn into cards.
🗄️ **Data:** SQLite. One file for expenses, one for trips.
🐳 **Deploy:** Docker Compose + Caddy for automatic HTTPS, on an Oracle Cloud Always Free VM.
⚙️ **Server:** gunicorn with **one worker, several threads**. That's on purpose: the AI session and the recurring-expense scheduler live in memory, so more workers would break them.
💾 **Backups:** nightly SQLite backups, kept on the server and copied to Google Drive.

Total hosting cost: €0. Total moving parts: few enough that I can reason about all of them.

Part 4 covers the dull-sounding thing that mattered most: testing. 👇

[diagram: Phone → Caddy (HTTPS) → Dash/Flask → ADK agent → SQLite]

#Docker #SQLite #Python #SelfHosting

---

## Post 4: Quality and security

**1,360 tests passed. That didn't mean my tests were good.** 🧪

This started as a "log my coffee" app. But it holds my real spending, so I treated it like a product: one small PR per concern, tests first.

Then I added mutation checks. I deliberately break the code to see whether the tests notice. Several times they didn't, and that exposed real gaps.

I also ran a full review for bugs, edge cases and security, which turned into about ten PRs:
🔒 Hashed-password login, lockout after repeated failures, and a separate API token for the Apple Pay endpoint.
🛡️ Security headers and a request size cap.
📄 CSV export protected against formula injection (a cell starting with `=` can execute in Excel).
✅ Strict validation: real dates, finite amounts, known categories.
🖱️ Double-tap guards, because most of my "bugs" were duplicates.

My biggest lessons:
1. Boring infrastructure wins.
2. Duplicates matter more than clever AI.
3. Green tests are not proof of good tests.

What's next: merchant aliases, so cryptic bank names turn into ones I recognise, and a real Apple Pay payment test.

If you're shipping AI features, how do you test them? I'd love to compare notes. 👇

🔗 [GitHub link]

#SoftwareTesting #AI #BuildInPublic #Security
