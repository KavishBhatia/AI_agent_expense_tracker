"""CI/CD: tests run on every pull request; after a merge to main the tested commit is deployed over SSH.

The workflow file is checked as text/YAML (rules a reviewer would check by eye), and the server-side
deploy script is run under bash with stub `git` / `docker` programs on PATH, so nothing real is touched.
"""
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "ci.yml"
SCRIPT = ROOT / "scripts" / "deploy_server.sh"

OLD = "a" * 40
NEW = "b" * 40


def workflow():
    return yaml.safe_load(WORKFLOW_PATH.read_text())


def triggers():
    wf = workflow()
    return wf.get("on", wf.get(True))  # YAML 1.1 reads a bare `on` as True


class TestWorkflowTriggersAndPermissions:
    def test_runs_on_pull_requests_and_on_pushes_to_main(self):
        t = triggers()
        assert "pull_request" in t
        assert t["push"]["branches"] == ["main"]

    def test_can_be_started_by_hand_for_a_redeploy(self):
        assert "workflow_dispatch" in triggers()

    def test_never_uses_pull_request_target(self):
        # public repo: a fork's pull request must never run with our secrets
        assert "pull_request_target" not in WORKFLOW_PATH.read_text()

    def test_token_is_read_only(self):
        assert workflow()["permissions"] == {"contents": "read"}


class TestTestJob:
    def test_runs_the_suite_from_the_lock_file(self):
        steps = "\n".join(str(s.get("run", "")) for s in workflow()["jobs"]["test"]["steps"])
        assert "uv sync --frozen" in steps
        assert "uv run pytest" in steps

    def test_has_node_so_the_search_toggle_tests_do_not_skip(self):
        uses = [s.get("uses", "") for s in workflow()["jobs"]["test"]["steps"]]
        assert any(u.startswith("actions/setup-node@") for u in uses)


class TestDeployJob:
    def job(self):
        return workflow()["jobs"]["deploy"]

    def test_waits_for_the_tests(self):
        assert self.job()["needs"] == "test"

    def test_only_deploys_main_pushes_or_manual_runs(self):
        cond = self.job()["if"]
        assert "refs/heads/main" in cond
        assert "push" in cond and "workflow_dispatch" in cond

    def test_is_switched_on_by_a_repository_variable(self):
        assert "vars.DEPLOY_ENABLED == 'true'" in self.job()["if"]

    def test_uses_the_protected_production_environment(self):
        assert self.job()["environment"] == "production"

    def test_deploys_do_not_overlap_or_cancel_each_other(self):
        c = self.job()["concurrency"]
        assert c["cancel-in-progress"] is False

    def test_has_a_timeout_for_the_slow_build(self):
        assert self.job()["timeout-minutes"] >= 10

    def test_ssh_checks_the_pinned_host_key(self):
        text = WORKFLOW_PATH.read_text()
        assert "StrictHostKeyChecking=yes" in text
        assert "DEPLOY_KNOWN_HOSTS" in text
        assert "StrictHostKeyChecking=no" not in text
        assert "ssh-keyscan" not in text  # no trust-on-first-use inside the workflow

    def test_deploys_the_commit_that_was_tested(self):
        assert '"deploy ${GITHUB_SHA}"' in WORKFLOW_PATH.read_text()

    def test_secrets_are_never_echoed(self):
        for step in self.job()["steps"]:
            run = str(step.get("run", ""))
            assert not re.search(r"echo[^\n]*secrets\.", run)
            assert "set -x" not in run


class TestThirdPartyActionsArePinned:
    def test_every_external_action_is_pinned_to_a_full_commit_sha(self):
        uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", WORKFLOW_PATH.read_text(), re.M)
        assert uses, "expected at least one action"
        for u in uses:
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u), f"not pinned to a SHA: {u}"


# ---- server-side script, run under bash with stubs --------------------------------------------

STUB_GIT = r"""#!/usr/bin/env bash
echo "git $*" >> "$STUB_LOG"
case "$1" in
  rev-parse)
    if grep -q "^git merge --ff-only" "$STUB_LOG"; then echo "$STUB_MERGED_HEAD"; else echo "$STUB_HEAD"; fi ;;
  merge-base) exit "${STUB_ANCESTOR:-0}" ;;
esac
exit 0
"""

STUB_DOCKER = r"""#!/usr/bin/env bash
echo "docker $*" >> "$STUB_LOG"
case "$*" in
  *healthz*)
    n=$(grep -c "healthz" "$STUB_LOG")
    if [ -n "${STUB_HEALTH_PASSES:-}" ]; then
      # healthy for the first N probes of the whole run, then crashing
      [ "$n" -le "$STUB_HEALTH_PASSES" ] && exit 0 || exit 1
    fi
    exit "${STUB_HEALTH:-0}" ;;
  *backup_db*) exit "${STUB_BACKUP:-0}" ;;
  "compose up -d --build")
    n=$(grep -c "^docker compose up" "$STUB_LOG")
    [ "$n" -eq 1 ] && exit "${STUB_UP1:-0}"
    exit "${STUB_UP2:-0}" ;;
esac
exit 0
"""


def run_script(command, *, ancestor=0, health=0, backup=0, up1=0, up2=0, merged_head=NEW,
               health_passes=None, lock_exists=False):
    """Run deploy_server.sh with SSH_ORIGINAL_COMMAND=command; returns (returncode, log_lines, output)."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        for name, body in (("git", STUB_GIT), ("docker", STUB_DOCKER)):
            p = bin_dir / name
            p.write_text(body)
            p.chmod(p.stat().st_mode | stat.S_IEXEC)
        app_dir = tmp / "app"
        app_dir.mkdir()
        log = tmp / "calls.log"
        log.write_text("")
        env = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "EXPENSEAI_DIR": str(app_dir),
            "STUB_LOG": str(log),
            "STUB_HEAD": OLD,
            "STUB_ANCESTOR": str(ancestor),
            "STUB_HEALTH": str(health),
            "STUB_BACKUP": str(backup),
            "STUB_UP1": str(up1),
            "STUB_UP2": str(up2),
            "STUB_MERGED_HEAD": merged_head,
            "EXPENSEAI_LOCK": str(tmp / "deploy.lock"),
            "HEALTH_TRIES": "2",
            "HEALTH_SLEEP": "0",
            "HEALTH_SETTLE": "0",
            "HOME": str(tmp),
        }
        if health_passes is not None:
            env["STUB_HEALTH_PASSES"] = str(health_passes)
        if lock_exists:
            (tmp / "deploy.lock").mkdir()
        if command is not None:
            env["SSH_ORIGINAL_COMMAND"] = command
        r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
        run_script.lock_left = (tmp / "deploy.lock").exists()
        return r.returncode, log.read_text().splitlines(), r.stdout + r.stderr


def index_of(lines, pattern):
    for i, l in enumerate(lines):
        if re.search(pattern, l):
            return i
    raise AssertionError(f"{pattern!r} not in {lines}")


class TestDeployScriptRefusesBadInput:
    def test_refuses_anything_but_deploy_and_a_full_lowercase_sha(self):
        bad = [None, "", "deploy", "deploy abc123", "deploy " + "B" * 40, "deploy " + NEW + " extra",
               "deploy " + NEW + "; rm -rf /", "bash", "deploy " + "g" * 40, "deploy  " + NEW,
               "deploy " + NEW + "0", "deploy $(id)"]
        for cmd in bad:
            code, lines, out = run_script(cmd)
            assert code != 0, f"accepted {cmd!r}"
            assert lines == [], f"ran something for {cmd!r}: {lines}"


class TestDeployScriptHappyPath:
    def test_updates_builds_checks_health_then_cleans_up_in_order(self):
        code, lines, out = run_script("deploy " + NEW)
        assert code == 0, out
        fetch = index_of(lines, r"^git fetch")
        merge = index_of(lines, rf"^git merge --ff-only( --quiet)? {NEW}$")
        up = index_of(lines, r"^docker compose up -d --build$")
        health = index_of(lines, "healthz")
        prune = index_of(lines, r"^docker image prune")
        assert fetch < merge < up < health < prune
        assert NEW in out

    def test_target_must_be_on_origin_main(self):
        code, lines, _ = run_script("deploy " + NEW, ancestor=1)
        assert code != 0
        assert not any(l.startswith("git merge --ff-only") or "docker compose up" in l for l in lines)

    def test_safety_backup_runs_in_the_uv_environment_like_the_documented_command(self):
        # a bare `python` in the container has no dependencies (dotenv...), so the backup silently failed
        code, lines, _ = run_script("deploy " + NEW)
        assert code == 0
        assert "docker compose exec -T app uv run --no-sync python scripts/backup_db.py --local" in lines

    def test_backup_command_is_the_one_the_deploy_guide_documents(self):
        # a command that works by hand is the best evidence it works in the container
        guide = (ROOT / "docs" / "deploy-oracle.md").read_text()
        assert "docker compose exec -T app uv run --no-sync python scripts/backup_db.py --local" in guide
        assert "docker compose exec -T app uv run --no-sync python scripts/backup_db.py --local" in SCRIPT.read_text()

    def test_a_failed_safety_backup_does_not_stop_the_deploy(self):
        code, lines, _ = run_script("deploy " + NEW, backup=1)
        assert code == 0
        assert any("docker compose up -d --build" in l for l in lines)

    def test_a_failed_safety_backup_shows_up_as_a_github_warning_annotation(self):
        # best effort must not be silent: the Actions run page gets a visible warning
        code, _, out = run_script("deploy " + NEW, backup=1)
        assert code == 0
        assert re.search(r"^::warning::.*backup", out, re.M)

    def test_no_warning_annotation_when_the_backup_works(self):
        _, _, out = run_script("deploy " + NEW)
        assert "::warning::" not in out


class TestDeployScriptRollsBack:
    def test_unhealthy_new_version_goes_back_to_the_previous_commit(self):
        code, lines, out = run_script("deploy " + NEW, health=1)
        assert code != 0
        reset = index_of(lines, rf"^git reset --hard( --quiet)? {OLD}$")
        ups = [i for i, l in enumerate(lines) if "docker compose up -d --build" in l]
        assert len(ups) == 2 and ups[1] > reset
        assert not any("image prune" in l for l in lines)
        assert "rolled back" in out.lower()


class TestFailedBuildRollsBackToo:
    def test_build_error_resets_the_checkout_and_rebuilds_the_old_version(self):
        code, lines, out = run_script("deploy " + NEW, up1=1)
        assert code == 1
        reset = index_of(lines, rf"^git reset --hard( --quiet)? {OLD}$")
        ups = [i for i, l in enumerate(lines) if l == "docker compose up -d --build"]
        assert len(ups) == 2 and ups[1] > reset
        assert not any("image prune" in l for l in lines)

    def test_exit_code_stays_one_even_if_the_rollback_build_fails_too(self):
        code, _, out = run_script("deploy " + NEW, up1=1, up2=1)
        assert code == 1
        assert "rollback failed" in out.lower()

    def test_rollback_is_health_checked_and_reported(self):
        code, lines, out = run_script("deploy " + NEW, health=1)
        assert code == 1
        reset = index_of(lines, rf"^git reset --hard( --quiet)? {OLD}$")
        assert any("healthz" in l for l in lines[reset:])  # old version probed after the rollback
        assert "rollback failed" in out.lower()  # stub health is always failing here


class TestOlderCommitIsNotReportedAsDeployed:
    def test_refuses_when_head_is_not_the_target_after_the_merge(self):
        code, lines, out = run_script("deploy " + NEW, merged_head=OLD)
        assert code != 0
        assert "deployed" not in out.lower().replace("not deployed", "")
        assert not any(l == "docker compose up -d --build" for l in lines)


class TestHealthMustStayUp:
    def test_a_release_that_answers_once_and_then_crashes_is_rolled_back(self):
        code, lines, out = run_script("deploy " + NEW, health_passes=1)
        assert code == 1
        assert any(l.startswith("git reset --hard") for l in lines)
        assert "deployed" not in out.lower().replace("rolled back", "")


class TestOneDeployAtATime:
    def test_a_second_deploy_is_refused_while_one_runs(self):
        code, lines, out = run_script("deploy " + NEW, lock_exists=True)
        assert code != 0
        assert lines == []
        assert "another deploy" in out.lower()

    def test_the_lock_is_released_after_a_run_even_a_failed_one(self):
        run_script("deploy " + NEW)
        assert run_script.lock_left is False
        run_script("deploy " + NEW, health=1)
        assert run_script.lock_left is False


class TestConnectionDropsDoNotKillTheDeploy:
    def test_script_ignores_hangup(self):
        assert re.search(r"^trap '' HUP", SCRIPT.read_text(), re.M)

    def test_ssh_sends_keepalives(self):
        text = WORKFLOW_PATH.read_text()
        assert "ServerAliveInterval=30" in text and "ServerAliveCountMax=" in text
