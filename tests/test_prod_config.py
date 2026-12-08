"""Run settings from the environment and the health endpoint."""
import pytest

from expense_tracker_agent.config import run_settings


def test_defaults_are_local_and_safe():
    s = run_settings({})
    assert s == {"host": "127.0.0.1", "port": 8050, "debug": False}


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on"])
def test_debug_can_be_switched_on(value):
    assert run_settings({"APP_DEBUG": value})["debug"] is True


@pytest.mark.parametrize("value", ["", "0", "false", "no", "maybe"])
def test_debug_off_for_anything_else(value):
    assert run_settings({"APP_DEBUG": value})["debug"] is False


def test_host_and_port_from_env():
    s = run_settings({"HOST": "0.0.0.0", "PORT": "9000"})
    assert s["host"] == "0.0.0.0" and s["port"] == 9000


def test_bad_port_is_a_clear_error():
    with pytest.raises(ValueError, match="PORT"):
        run_settings({"PORT": "abc"})
    with pytest.raises(ValueError, match="PORT"):
        run_settings({"PORT": "70000"})


def test_healthz_is_ok_and_leaks_nothing(real_app):
    app_module = real_app
    resp = app_module.server.test_client().get("/healthz")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}


def test_healthz_does_no_application_work(monkeypatch, real_app):
    """A liveness probe must not trigger the recurring catch-up (it writes rows)."""
    app_module = real_app
    calls = []
    monkeypatch.setattr(app_module.recurring, "ensure_generated_today", lambda *a, **k: calls.append(1))
    client = app_module.server.test_client()
    assert client.get("/healthz").status_code == 200
    assert calls == []
    client.get("/")  # a real page still runs the catch-up
    assert calls == [1]


def test_docker_build_context_excludes_secrets_and_data():
    """data/ holds the databases, backups and the Google Drive token + credentials; none of it
    may be copied into the image by `COPY . .`."""
    from pathlib import Path
    lines = {ln.strip() for ln in (Path(__file__).resolve().parent.parent / ".dockerignore").read_text().splitlines()}
    assert {".env", "data", ".git"} <= lines
