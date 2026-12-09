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
# needs to change. Settings (for tests): EXPENSEAI_DIR, EXPENSEAI_LOCK, HEALTH_TRIES, HEALTH_SLEEP, HEALTH_SETTLE.
set -euo pipefail

# If the SSH connection drops mid-deploy, sshd would hang up on this script and leave a half-updated
# server. Ignore the hangup so the deploy (and a rollback, if needed) always finishes.
trap '' HUP

APP_DIR="${EXPENSEAI_DIR:-$HOME/AI_agent_expense_tracker}"
HEALTH_TRIES="${HEALTH_TRIES:-30}"
HEALTH_SLEEP="${HEALTH_SLEEP:-2}"
HEALTH_SETTLE="${HEALTH_SETTLE:-5}"
LOCK_DIR="${EXPENSEAI_LOCK:-/tmp/expenseai-deploy.lock}"

command_text="${SSH_ORIGINAL_COMMAND:-}"
if [[ ! "$command_text" =~ ^deploy\ ([0-9a-f]{40})$ ]]; then
    echo "refused: expected 'deploy <40-character commit sha>'" >&2
    exit 2
fi
target="${BASH_REMATCH[1]}"

# One deploy at a time (mkdir is atomic and works everywhere, unlike flock on a Mac).
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    echo "refused: another deploy is running (remove $LOCK_DIR if none is)" >&2
    exit 4
fi
trap 'rmdir "$LOCK_DIR"' EXIT

cd "$APP_DIR"
previous="$(git rev-parse HEAD)"

git fetch --quiet origin main
if ! git merge-base --is-ancestor "$target" origin/main; then
    echo "refused: $target is not on origin/main" >&2
    exit 3
fi
git merge --ff-only --quiet "$target"
# An older commit on main merges as "already up to date" and would be reported as deployed.
if [[ "$(git rev-parse HEAD)" != "$target" ]]; then
    echo "refused: $target is older than what the server already runs; revert in a pull request to go back" >&2
    exit 5
fi

# Safety copy of the databases first. Best effort: a failed copy must not block the deploy, but the "::warning::" line is shown on the GitHub run page.
docker compose exec -T app uv run --no-sync python scripts/backup_db.py --local \
    || echo "::warning::pre-deploy backup failed; deploying anyway. Run the backup by hand and check docs/deploy-oracle.md."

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

# Healthy means: answers now, and still answers a few seconds later (a crash loop can pass one probe).
healthy_and_stable() {
    healthy || return 1
    sleep "$HEALTH_SETTLE"
    healthy
}

# Go back to the previous commit, rebuild it, check it, and always exit non-zero so the run turns red.
rollback() {
    echo "$1: rolled back to $previous" >&2
    git reset --hard --quiet "$previous"
    if docker compose up -d --build && healthy; then
        echo "the previous version is running again" >&2
    else
        echo "ROLLBACK FAILED: the site may be down, check the server by hand" >&2
    fi
    exit 1
}

if ! docker compose up -d --build; then
    rollback "build failed"
fi
if healthy_and_stable; then
    docker image prune -f >/dev/null
    echo "deployed $target"
    exit 0
fi
rollback "health check failed"
