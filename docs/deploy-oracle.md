# Deploying ExpenseAI online (Oracle Always Free VM)

Goal: reach the app from anywhere over HTTPS, behind the login, with the data on a disk that survives restarts and a nightly backup that leaves the server.

Steps 1 and 2 are specific to Oracle Cloud. **Steps 3 to 10 work on any Linux server with Docker**, so if Oracle sign-up stays blocked you can use another VM and skip 1 and 2.

> Not verified by me: Oracle's console wording, which free shapes are available in your region, and the DuckDNS web pages change over time. Where a step says "look for", use the closest label you see.

## What runs where

```
Internet --443--> Caddy (HTTPS, certificate renewed automatically) --> app (gunicorn, one worker)
                                                                         |
                                                              ./data on the server
                                                  expenses.db, trips.db, backups/, config/
```

Only ports 80 and 443 are published. The app port (8050) is never reachable from outside. The login guards every page and callback; `/healthz`, `/login` and `/logout` are the only open paths.

## 1. Create the Oracle VM

1. Sign up for Oracle Cloud "Always Free" (card needed for identity verification). Pick a home region; it cannot be changed later.
2. Create a compute instance: image **Ubuntu 24.04** (22.04 also fine; not 20.04, which is out of standard support), shape from the Always Free list:
   - **Ampere `VM.Standard.A1.Flex`** (ARM, up to 4 OCPU / 24 GB free): the better server, e.g. 2 OCPU / 12 GB. The Docker image is multi-arch.
   - **AMD `VM.Standard.E2.1.Micro`** (x86, 1 GB RAM): works for one user **with the swap file in section 3**. Under "Change shape" it is listed in "Specialty and previous generation".
   - "Out of capacity" errors are common for A1 (they name the availability domain). Try another availability domain, a smaller size, a later time of day, or the Micro. Do not click "Upgrade" to make it work unless you want a pay-as-you-go account.
   - Leave Shielded instance and Confidential computing off; keep the default boot volume (~47 GB).
3. SSH: use a key just for this server. `ssh-keygen -t ed25519 -f ~/.ssh/oracle_expenseai -C expenseai-oracle`, then paste the content of `~/.ssh/oracle_expenseai.pub` under "paste public keys". Never paste the file without `.pub`. Log in with `ssh -i ~/.ssh/oracle_expenseai ubuntu@<public-ip>`.
4. Networking: on a new account there is no network yet, so choose "Create new virtual cloud network" and "Create new public subnet", and switch on "Automatically assign public IPv4 address". If the instance ends up without a public IP: instance, Attached VNICs, primary VNIC, IP administration, edit the private IP, "Ephemeral public IP".
5. Note the instance's **public IP**.
6. Network: in the instance's subnet **security list** (or network security group) add ingress rules for TCP **80** and **443** from `0.0.0.0/0`. Keep SSH (22) as it is; restricting it to your own IP is better if your IP is stable.

## 2. Free HTTPS name

Caddy needs a domain name to get a certificate. A free one:

1. Sign in at duckdns.org and create a subdomain, e.g. `myexpenses` (gives `myexpenses.duckdns.org`). Set its IP to the VM's public IP.
2. Keep the DuckDNS **token** private; it is not needed again unless the IP changes. (An Oracle public IP stays the same while the instance exists; reserve it if you want certainty.)

## 3. Prepare the server

First check the server size, and add a swap file if it has about 1 GB of RAM (the Micro shape). It is a safety net so builds and the app are not killed when memory runs short:

```bash
free -h
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

Check that SSH only accepts your key (Ubuntu cloud images do this by default):

```bash
sudo sshd -T | grep -Ei 'passwordauthentication|permitrootlogin|pubkeyauthentication'
# want: passwordauthentication no, pubkeyauthentication yes
```

Port 22 must be open to reach the server; limiting it to your own IP in the security list (`<your-ip>/32`) removes almost all bot traffic, but you must update the rule when your IP changes. Never restrict ports 80 and 443.

```bash
ssh ubuntu@<public-ip>
sudo apt-get update && sudo apt-get -y upgrade
curl -fsSL https://get.docker.com | sudo sh        # Docker + compose plugin
sudo usermod -aG docker $USER && exit              # log in again so the group applies
```

Open the VM's own firewall. Oracle's Ubuntu images block everything except SSH with `iptables`, even when the security list is open (a commonly needed step; if `curl` from outside still times out, this is why):

```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80  -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo apt-get -y install iptables-persistent && sudo netfilter-persistent save
```

Note: Docker publishes ports by editing iptables itself, so `ufw` rules do not restrict published ports. That is fine here because only 80 and 443 are published.

## 4. Get the code and configure it

```bash
git clone https://github.com/KavishBhatia/AI_agent_expense_tracker.git
cd AI_agent_expense_tracker
mkdir -p data/config && sudo chown -R 1000:1000 data     # the container runs as uid 1000
```

Create the login values **on your laptop** (so the password never touches the server in plain text):

```bash
uv run python scripts/hash_password.py
```

Then create `.env` on the server (`nano .env`, then `chmod 600 .env`). Keep the single quotes around the hash and the secret, because `$` signs mean something to Docker otherwise:

```
DOMAIN=myexpenses.duckdns.org
APP_ENV=production
APP_USERNAME=your-username
APP_PASSWORD_HASH='scrypt:...'
SECRET_KEY='...64 hex characters...'
GOOGLE_API_KEY=...
GROQ_API_KEY=...
```

The app refuses to start in production without the three login values. `.env` is never committed and never copied into the image.

## 5. Move your existing data (optional but usual)

On the laptop, make consistent copies (safe while the app runs) and upload them:

```bash
sqlite3 expenses.db ".backup /tmp/expenses.db"
sqlite3 trips.db    ".backup /tmp/trips.db"
scp /tmp/expenses.db /tmp/trips.db ubuntu@<public-ip>:AI_agent_expense_tracker/data/
ssh ubuntu@<public-ip> 'sudo chown 1000:1000 ~/AI_agent_expense_tracker/data/*.db'
```

Keep the laptop copies until the online app has been checked. Starting with an empty `data/` also works; the app creates fresh databases.

## 6. Start

```bash
docker compose up -d --build
docker compose logs -f app        # Ctrl+C when you see gunicorn listening
```

Check from your phone on mobile data:

1. `https://myexpenses.duckdns.org/healthz` shows `{"status":"ok"}`.
2. `https://myexpenses.duckdns.org/` redirects to the login page, the certificate is valid.
3. Log in, add an expense, then `docker compose restart app` and confirm it is still there.

Certificates: Caddy asks Let's Encrypt on the first request; allow a minute. If it fails, `docker compose logs caddy` says why (usually port 80 or 443 not reachable, or the DNS name not pointing at the VM yet).

## 7. Nightly backups

The script makes a consistent copy of both databases into `data/backups/` (30 days kept) and, if configured, uploads it to Google Drive. Run once by hand:

```bash
docker compose exec -T app uv run --no-sync python scripts/backup_db.py --local
ls data/backups
```

**Google Drive copy (off the server):** if your laptop already uploads backups, `~/.config/expense_tracker/` has `credentials.json` and `gdrive_token.json` (otherwise run `uv run python scripts/backup_db.py --auth` on the laptop first). Copy both to the server:

```bash
scp ~/.config/expense_tracker/credentials.json ~/.config/expense_tracker/gdrive_token.json \
    ubuntu@<public-ip>:AI_agent_expense_tracker/data/config/
ssh ubuntu@<public-ip> 'sudo chown 1000:1000 ~/AI_agent_expense_tracker/data/config/*'
```

The token is limited to files the app itself created in Drive (`drive.file` scope). Test: `docker compose exec -T app uv run --no-sync python scripts/backup_db.py` (without `--local`) and look in the `ExpenseTrackerBackups` Drive folder.

Schedule it with cron on the server (`crontab -e`):

```
0 2 * * * cd $HOME/AI_agent_expense_tracker && docker compose exec -T app uv run --no-sync python scripts/backup_db.py >> data/backup-cron.log 2>&1
```

## 8. Restore from a backup

Do this once on purpose before you rely on it:

```bash
cd ~/AI_agent_expense_tracker
docker compose stop app
cp data/backups/expenses_2026-12-03.db data/expenses.db        # pick the date you want
cp data/backups/trips_2026-12-03.db    data/trips.db
sudo chown 1000:1000 data/*.db
docker compose start app
```

From Google Drive: download the files from the `ExpenseTrackerBackups` folder and `scp` them into `data/backups/` first.

## 9. Updates and rollback

```bash
cd ~/AI_agent_expense_tracker
git pull
docker compose up -d --build
```

Roll back with `git checkout <previous-commit>` and the same `docker compose up -d --build`. The data in `./data` is untouched by rebuilds.

## 10. Change the password or lock everything down

- New password: run `scripts/hash_password.py` on the laptop, replace `APP_PASSWORD_HASH` in the server's `.env`, run `docker compose up -d`. All existing sessions end.
- Locked out by five wrong attempts: wait 15 minutes, or `docker compose restart app` (the lockout lives in memory).
- Rotate an API key: edit `.env`, `docker compose up -d`.
- The VM is yours to keep patched: `sudo apt-get update && sudo apt-get -y upgrade` now and then, and `docker compose pull caddy && docker compose up -d` for Caddy.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Browser cannot connect on 443 | Security list rule missing, or the VM `iptables` step in section 3 skipped |
| Certificate error | DNS name not pointing at the VM yet, port 80 blocked; see `docker compose logs caddy` |
| App container restarts in a loop | `docker compose logs app`: usually a missing login value (production fails closed) or `data/` owned by root (`sudo chown -R 1000:1000 data`) |
| Logged out after every restart | `SECRET_KEY` missing or changing; it must be set in `.env` |
| Chat says Gemini unavailable | Check `GOOGLE_API_KEY`; the Groq backup and the offline rules still save the expense |
| Backup finds no Drive token | Copy the token and credentials as in section 7 |
