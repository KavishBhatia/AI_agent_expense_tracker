"""Login: every route is closed without a session; lockout, cookie flags, safe redirects."""
import pytest
from flask import Flask
from werkzeug.security import generate_password_hash

from expense_tracker_agent.auth import (
    AuthConfigError,
    AuthState,
    init_auth,
    load_auth_config,
    safe_next_url,
)

PASSWORD = "correct horse battery staple"
HASH = generate_password_hash(PASSWORD)


def good_env(**extra):
    env = {"APP_USERNAME": "kavish", "APP_PASSWORD_HASH": HASH, "SECRET_KEY": "s" * 40}
    env.update(extra)
    return env


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make_app(env=None, clock=None):
    """A tiny Flask app that looks like the real one: pages, Dash endpoints, health, assets."""
    app = Flask(__name__)

    @app.get("/")
    def home():
        return "home"

    @app.get("/history")
    def history():
        return "history"

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/_dash-layout")
    def layout():
        return {"secret": "layout"}

    @app.post("/_dash-update-component")
    def update():
        return {"secret": "data"}

    @app.get("/_dash-dependencies")
    def deps():
        return []

    @app.get("/assets/custom.css")
    def css():
        return "css"

    init_auth(app, good_env() if env is None else env, clock=clock or Clock())
    return app


def do_login(client, **overrides):
    data = {"username": "kavish", "password": PASSWORD}
    data.update(overrides.pop("data", {}))
    return client.post("/login", data=data, **overrides)


# ---------------------------------------------------------------- configuration

def test_no_auth_config_outside_production_means_open_app():
    assert load_auth_config({}) is None


def test_production_without_credentials_refuses_to_start():
    with pytest.raises(AuthConfigError):
        load_auth_config({"APP_ENV": "production"})


@pytest.mark.parametrize("missing", ["APP_USERNAME", "APP_PASSWORD_HASH", "SECRET_KEY"])
def test_production_needs_all_three(missing):
    env = good_env(APP_ENV="production")
    del env[missing]
    with pytest.raises(AuthConfigError, match=missing):
        load_auth_config(env)


@pytest.mark.parametrize("missing", ["APP_USERNAME", "APP_PASSWORD_HASH"])
def test_partial_config_fails_closed_even_outside_production(missing):
    env = good_env()
    del env[missing]
    with pytest.raises(AuthConfigError):
        load_auth_config(env)


def test_plain_text_password_is_rejected_as_hash():
    with pytest.raises(AuthConfigError, match="hash"):
        load_auth_config(good_env(APP_PASSWORD_HASH="hunter2"))


def test_short_secret_key_is_rejected():
    with pytest.raises(AuthConfigError, match="SECRET_KEY"):
        load_auth_config(good_env(SECRET_KEY="short"))


def test_valid_config_loads():
    cfg = load_auth_config(good_env(APP_ENV="production"))
    assert cfg.username == "kavish" and cfg.production is True


# ---------------------------------------------------------------- the guard

@pytest.mark.parametrize("path", ["/", "/history", "/assets/custom.css", "/does-not-exist"])
def test_pages_redirect_to_login_when_logged_out(path):
    resp = make_app().test_client().get(path)
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("/login")


@pytest.mark.parametrize("method,path", [("get", "/_dash-layout"), ("get", "/_dash-dependencies"),
                                         ("post", "/_dash-update-component"), ("get", "/_reload-hash"), ("get", "/_favicon.ico"),
                                         ("get", "/_dash-component-suites/x.js")])
def test_dash_endpoints_refuse_when_logged_out(method, path):
    resp = getattr(make_app().test_client(), method)(path)
    assert resp.status_code == 401
    assert b"secret" not in resp.data


def test_post_to_any_page_is_401_not_a_redirect():
    resp = make_app().test_client().post("/history")
    assert resp.status_code in (401, 405) and resp.status_code != 302


def test_healthz_and_login_page_stay_open():
    client = make_app().test_client()
    assert client.get("/healthz").status_code == 200
    assert client.get("/login").status_code == 200


def test_everything_opens_after_login():
    client = make_app().test_client()
    assert do_login(client).status_code == 302
    assert client.get("/").data == b"home"
    assert client.get("/_dash-layout").status_code == 200
    assert client.post("/_dash-update-component").status_code == 200


def test_no_auth_configured_leaves_app_open():
    client = make_app(env={}).test_client()
    assert client.get("/").data == b"home"
    assert client.post("/_dash-update-component").status_code == 200


def test_tampered_session_cookie_is_logged_out():
    client = make_app().test_client()
    do_login(client)
    cookie = client.get_cookie("session")
    client.set_cookie("session", cookie.value[:-3] + ("AAA" if not cookie.value.endswith("AAA") else "BBB"))
    assert client.get("/").status_code == 302


def test_cookie_signed_with_another_secret_is_rejected():
    a = make_app(good_env(SECRET_KEY="a" * 40)).test_client()
    do_login(a)
    stolen = a.get_cookie("session").value
    b = make_app(good_env(SECRET_KEY="b" * 40)).test_client()
    b.set_cookie("session", stolen)
    assert b.get("/").status_code == 302


# ---------------------------------------------------------------- login behaviour

def test_wrong_password_and_wrong_user_look_identical():
    client = make_app().test_client()
    r1 = do_login(client, data={"password": "nope"})
    r2 = do_login(client, data={"username": "someone-else"})
    assert r1.status_code == r2.status_code == 401
    assert r1.data == r2.data
    assert client.get("/").status_code == 302


def test_missing_fields_are_a_failed_login_not_a_crash():
    client = make_app().test_client()
    assert client.post("/login", data={}).status_code == 401


def test_error_message_is_escaped():
    client = make_app().test_client()
    resp = client.post("/login", data={"username": "<script>alert(1)</script>", "password": "x",
                                       "next": '"><script>x</script>'})
    assert b"<script>alert(1)" not in resp.data and b"<script>x" not in resp.data


def test_cookie_flags_local():
    client = make_app().test_client()
    cookie = do_login(client).headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    assert "Secure" not in cookie
    assert "Max-Age=2592000" in cookie or "Expires=" in cookie  # 30 days, persistent


def test_cookie_secure_in_production():
    client = make_app(good_env(APP_ENV="production")).test_client()
    cookie = do_login(client).headers["Set-Cookie"]
    assert "Secure" in cookie and "HttpOnly" in cookie


def test_logout_closes_the_session():
    client = make_app().test_client()
    do_login(client)
    assert client.get("/").status_code == 200
    client.get("/logout")
    assert client.get("/").status_code == 302


def test_login_page_when_already_logged_in_goes_home():
    client = make_app().test_client()
    do_login(client)
    assert client.get("/login").status_code == 302


# ---------------------------------------------------------------- lockout

def test_five_failures_lock_out_even_the_right_password():
    clock = Clock()
    client = make_app(clock=clock).test_client()
    for _ in range(5):
        assert do_login(client, data={"password": "bad"}).status_code == 401
    assert do_login(client).status_code == 429
    assert client.get("/").status_code == 302


def test_lockout_expires_after_fifteen_minutes():
    clock = Clock()
    client = make_app(clock=clock).test_client()
    for _ in range(5):
        do_login(client, data={"password": "bad"})
    clock.now += 14 * 60
    assert do_login(client).status_code == 429
    clock.now += 2 * 60
    assert do_login(client).status_code == 302


def test_success_resets_the_failure_counter():
    clock = Clock()
    client = make_app(clock=clock).test_client()
    for _ in range(4):
        do_login(client, data={"password": "bad"})
    assert do_login(client).status_code == 302
    client.get("/logout")
    for _ in range(4):
        assert do_login(client, data={"password": "bad"}).status_code == 401
    assert do_login(client).status_code == 302


def test_old_failures_age_out():
    clock = Clock()
    client = make_app(clock=clock).test_client()
    for _ in range(4):
        do_login(client, data={"password": "bad"})
    clock.now += 16 * 60
    for _ in range(4):
        assert do_login(client, data={"password": "bad"}).status_code == 401
    assert do_login(client).status_code == 302


def test_lockout_is_per_client_address():
    clock = Clock()
    client = make_app(clock=clock).test_client()
    for _ in range(5):
        do_login(client, data={"password": "bad"}, environ_overrides={"REMOTE_ADDR": "10.0.0.1"})
    assert do_login(client, environ_overrides={"REMOTE_ADDR": "10.0.0.1"}).status_code == 429
    assert do_login(client, environ_overrides={"REMOTE_ADDR": "10.0.0.2"}).status_code == 302


def test_behind_proxy_the_forwarded_address_is_used_in_production():
    clock = Clock()
    client = make_app(good_env(APP_ENV="production"), clock=clock).test_client()
    h = {"X-Forwarded-For": "203.0.113.7"}
    for _ in range(5):
        do_login(client, data={"password": "bad"}, headers=h)
    assert do_login(client, headers=h).status_code == 429
    # a different visitor behind the same proxy is not locked out
    assert do_login(client, headers={"X-Forwarded-For": "198.51.100.9"}).status_code == 302


def test_forwarded_header_is_ignored_outside_production():
    clock = Clock()
    client = make_app(clock=clock).test_client()
    for i in range(5):  # attacker rotates a spoofed header to dodge the lockout
        do_login(client, data={"password": "bad"}, headers={"X-Forwarded-For": f"1.2.3.{i}"})
    assert do_login(client, headers={"X-Forwarded-For": "9.9.9.9"}).status_code == 429


# ---------------------------------------------------------------- redirect safety

@pytest.mark.parametrize("value,expected", [
    ("/history", "/history"),
    ("/history?x=1", "/history?x=1"),
    ("/", "/"),
    (None, "/"),
    ("", "/"),
    ("history", "/"),
    ("//evil.com", "/"),
    ("/\\evil.com", "/"),
    ("https://evil.com", "/"),
    ("javascript:alert(1)", "/"),
    ("/login", "/"),
    ("/\nevil", "/"),
])
def test_safe_next_url(value, expected):
    assert safe_next_url(value) == expected


def test_login_redirects_to_next_but_only_if_safe():
    client = make_app().test_client()
    assert do_login(client, data={"next": "/history"}).headers["Location"].endswith("/history")
    client.get("/logout")
    assert do_login(client, data={"next": "//evil.com"}).headers["Location"].endswith("/")


def test_unauthenticated_page_remembers_where_you_wanted_to_go():
    client = make_app().test_client()
    resp = client.get("/history")
    assert "next=%2Fhistory" in resp.headers["Location"] or "next=/history" in resp.headers["Location"]


# ---------------------------------------------------------------- the real Dash app

@pytest.fixture
def real_server(monkeypatch, real_app):
    app_module = real_app
    cfg = load_auth_config(good_env())
    monkeypatch.setitem(app_module.server.config, "AUTH", AuthState(cfg, clock=Clock()))
    monkeypatch.setattr(app_module.server, "secret_key", cfg.secret_key)
    return app_module


def test_real_app_pages_and_callbacks_are_closed(real_server):
    client = real_server.server.test_client()
    assert client.get("/").status_code == 302
    assert client.get("/history").status_code == 302
    assert client.get("/_dash-layout").status_code == 401
    assert client.get("/_dash-dependencies").status_code == 401
    assert client.post("/_dash-update-component", json={}).status_code == 401
    assert client.get("/healthz").status_code == 200


def test_real_app_works_after_login(real_server):
    client = real_server.server.test_client()
    assert do_login(client).status_code == 302
    assert client.get("/").status_code == 200
    assert client.get("/_dash-layout").status_code == 200


def test_recurring_catch_up_does_not_run_for_visitors_who_are_not_logged_in(real_server, monkeypatch):
    calls = []
    monkeypatch.setattr(real_server.recurring, "ensure_generated_today", lambda *a, **k: calls.append(1))
    client = real_server.server.test_client()
    client.get("/")
    client.post("/_dash-update-component", json={})
    assert calls == []
    do_login(client)
    assert calls == []  # the login request itself is not a reason to touch the data
    client.get("/")
    assert calls == [1]


def test_changing_the_password_ends_existing_sessions():
    app = make_app()
    client = app.test_client()
    do_login(client)
    assert client.get("/").status_code == 200
    new = load_auth_config(good_env(APP_PASSWORD_HASH=generate_password_hash("another one")))
    app.config["AUTH"] = AuthState(new, clock=Clock())
    assert client.get("/").status_code == 302


def test_hash_password_script_output_is_accepted_by_the_config(monkeypatch, capsys):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "hash_password", Path(__file__).resolve().parent.parent / "scripts" / "hash_password.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    answers = iter(["a long enough password", "a long enough password"])
    monkeypatch.setattr(script.getpass, "getpass", lambda *_: next(answers))
    assert script.main() == 0
    out = capsys.readouterr().out
    env = {}
    for line in out.splitlines():
        if line.startswith(("APP_PASSWORD_HASH=", "SECRET_KEY=")):
            key, _, value = line.partition("=")
            env[key] = value.split("  #")[0].strip("'")
    env["APP_USERNAME"] = "kavish"
    cfg = load_auth_config(env)
    assert check_ok(cfg, "a long enough password")
    assert "a long enough password" not in out


def test_hash_password_script_rejects_short_or_mismatched(monkeypatch, capsys):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "hash_password2", Path(__file__).resolve().parent.parent / "scripts" / "hash_password.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(script.getpass, "getpass", lambda *_: "short")
    assert script.main() == 1
    answers = iter(["long enough password 1", "long enough password 2"])
    monkeypatch.setattr(script.getpass, "getpass", lambda *_: next(answers))
    assert script.main() == 1


def check_ok(cfg, password):
    from werkzeug.security import check_password_hash
    return check_password_hash(cfg.password_hash, password)


def test_login_starts_a_fresh_session():
    client = make_app().test_client()
    with client.session_transaction() as sess:
        sess["leftover"] = "from before"
    do_login(client)
    with client.session_transaction() as sess:
        assert "leftover" not in sess and sess["user"] == "kavish"
