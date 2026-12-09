#!/usr/bin/env bash
# Server side of the automatic deploy (see docs/deploy-oracle.md, "Automatic deploys").
#
# Install once on the VM, owned by root so a `git pull` can never rewrite it while it runs:
#   sudo install -m 755 -o root -g root scripts/deploy_server.sh /usr/local/bin/expenseai-deploy
# and give the GitHub deploy key exactly this one job in ~/.ssh/authorized_keys:
#   command="/usr/local/bin/expenseai-deploy",restrict ssh-ed25519 AAAA... expenseai-github-deploy
#
# GitHub runs `ssh <user>@<host> "deploy <40-character commit sha>"`; sshd hands that text to this
# script in SSH_ORIGINAL_COMMAND. Anything else is refused. After a re-install of this file, nothing else
# needs to change. Settings (for tests): EXPENSEAI_DIR, HEALTH_TRIES, HEALTH_SLEEP.
set -euo pipefail

APP_DIR="${EXPENSEAI_DIR:-$HOME/AI_agent_expense_tracker}"
HEALTH_TRIES="${HEALTH_TRIES:-30}"
HEALTH_SLEEP="${HEALTH_SLEEP:-2}"

command_text="${SSH_ORIGINAL_COMMAND:-}"
if [[ ! "$command_text" =~ ^deploy\ ([0-9a-f]{40})$ ]]; then
    echo "refused: expected 'deploy <40-character commit sha>'" >&2
    exit 2
fi
target="${BASH_REMATCH[1]}"

cd "$APP_DIR"
previous="$(git rev-parse HEAD)"

git fetch --quiet origin main
if ! git merge-base --is-ancestor "$target" origin/main; then
    echo "refused: $target is not on origin/main" >&2
    exit 3
fi
git merge --ff-only --quiet "$target"

# Safety copy of the databases first. Best effort: a failed copy must not block the deploy.
docker compose exec -T app python scripts/backup_db.py --local \
    || echo "warning: pre-deploy backup failed, continuing" >&2

healthy() {
    local i
    for ((i = 1; i <= HEALTH_TRIES; i++)); do
        if docker compose exec -T app python -c \
            "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8050/healthz', timeout=3).status == 200 else 1)" \
            >/dev/null 2>&1; then
            return 0
        fi
        sleep "$HEALTH_SLEEP"
    done
    return 1
}

docker compose up -d --build
if healthy; then
    docker image prune -f >/dev/null
    echo "deployed $target"
    exit 0
fi

echo "health check failed: rolled back to $previous" >&2
git reset --hard --quiet "$previous"
docker compose up -d --build
exit 1
