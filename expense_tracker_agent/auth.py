"""Single-user login for the web app.

One username + password (stored as a hash), a signed session cookie, a per-address lockout
after repeated failures, and a guard that closes every route (pages and Dash callbacks)
for visitors who are not logged in. With no credentials configured and APP_ENV not
"production" the app stays open, as it is on the laptop; in production it refuses to start.
"""
import hashlib
import hmac
import threading
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable, Mapping, Optional
from urllib.parse import quote, urlsplit

from flask import Flask, current_app, jsonify, redirect, render_template_string, request, session
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash

MAX_FAILURES = 5
LOCKOUT_SECONDS = 15 * 60
SESSION_DAYS = 30
MIN_SECRET_LENGTH = 32
OPEN_PATHS = frozenset({"/login", "/logout", "/healthz", "/metrics"})  # /metrics: local scraper only, see metrics.py
# Open to the login guard because they check their own Bearer token (see shortcut.py).
TOKEN_PATHS = frozenset({"/api/expense"})


class AuthConfigError(RuntimeError):
    """The login settings are missing or invalid."""


@dataclass(frozen=True)
class AuthConfig:
    username: str
    password_hash: str
    secret_key: str
    production: bool

    @property
    def fingerprint(self) -> str:
        """Changes with the username or password, which ends all existing sessions."""
        return hashlib.sha256(f"{self.username}\0{self.password_hash}".encode()).hexdigest()[:24]


def _looks_like_hash(value: str) -> bool:
    method, _, rest = value.partition("$")
    return method.startswith(("scrypt", "pbkdf2")) and "$" in rest


def load_auth_config(env: Mapping[str, str]) -> Optional[AuthConfig]:
    production = env.get("APP_ENV", "").strip().lower() == "production"
    username = env.get("APP_USERNAME", "").strip()
    password_hash = env.get("APP_PASSWORD_HASH", "").strip()
    secret_key = env.get("SECRET_KEY", "")
    if not production and not (username or password_hash):
        return None
    missing = [name for name, value in (("APP_USERNAME", username), ("APP_PASSWORD_HASH", password_hash))
               if not value]
    if missing:
        raise AuthConfigError("Login is not configured, missing: " + ", ".join(missing))
    if not _looks_like_hash(password_hash):
        raise AuthConfigError("APP_PASSWORD_HASH must be a password hash, not the password "
                              "(create one with scripts/hash_password.py)")
    if len(secret_key) < MIN_SECRET_LENGTH:
        raise AuthConfigError(f"SECRET_KEY must be at least {MIN_SECRET_LENGTH} characters")
    return AuthConfig(username, password_hash, secret_key, production)


class LoginLimiter:
    """Locks an address out for LOCKOUT_SECONDS after MAX_FAILURES failed logins in that time."""

    def __init__(self, clock: Callable[[], float]):
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, list] = {}  # address -> [failures, first_failure_at]

    def is_locked(self, address: str) -> bool:
        with self._lock:
            entry = self._entries.get(address)
            if entry is None:
                return False
            if self._clock() - entry[1] >= LOCKOUT_SECONDS:
                del self._entries[address]
                return False
            return entry[0] >= MAX_FAILURES

    def record_failure(self, address: str) -> None:
        with self._lock:
            now = self._clock()
            entry = self._entries.get(address)
            if entry is None or now - entry[1] >= LOCKOUT_SECONDS:
                self._entries[address] = [1, now]
            else:
                entry[0] += 1
            if len(self._entries) > 1000:  # never grow without bound
                self._entries = {a: e for a, e in self._entries.items() if now - e[1] < LOCKOUT_SECONDS}

    def reset(self, address: str) -> None:
        with self._lock:
            self._entries.pop(address, None)


class AuthState:
    def __init__(self, config: AuthConfig, clock: Callable[[], float] = time.monotonic):
        self.config = config
        self.limiter = LoginLimiter(clock)


def safe_next_url(value: Optional[str]) -> str:
    """Where to go after login: only a local path, never another site or the login page."""
    if not value or not value.startswith("/") or value.startswith("//"):
        return "/"
    if any(ch in value for ch in "\\\r\n\t") or value.startswith("/login"):
        return "/"
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return "/"
    return value


_LOGIN_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ExpenseAI - Log in</title>
<style>
body{font-family:system-ui,sans-serif;background:#f0fdfa;margin:0;display:flex;min-height:100vh;
align-items:center;justify-content:center}
form{background:#fff;padding:32px;border-radius:12px;box-shadow:0 2px 12px rgba(0,0,0,.08);width:320px}
h1{margin:0 0 20px;font-size:22px;color:#0f766e}
label{display:block;font-size:14px;margin:12px 0 4px;color:#334155}
input{width:100%;box-sizing:border-box;padding:10px;border:1px solid #cbd5e1;border-radius:8px;font-size:16px}
button{margin-top:20px;width:100%;padding:11px;background:#0d9488;color:#fff;border:0;border-radius:8px;
font-size:16px;cursor:pointer}
.err{background:#fef2f2;color:#b91c1c;padding:10px;border-radius:8px;font-size:14px;margin-bottom:8px}
</style></head><body>
<form method="post" action="/login">
<h1>ExpenseAI</h1>
{% if error %}<div class="err" role="alert">{{ error }}</div>{% endif %}
<input type="hidden" name="next" value="{{ next }}">
<label for="username">Username</label>
<input id="username" name="username" autocomplete="username" maxlength="256" autofocus required>
<label for="password">Password</label>
<input id="password" name="password" type="password" autocomplete="current-password" maxlength="256" required>
<button type="submit">Log in</button>
</form></body></html>"""


def _is_logged_in(state: AuthState) -> bool:
    return (session.get("user") == state.config.username
            and hmac.compare_digest(str(session.get("fp", "")), state.config.fingerprint))


def _guard():
    state: Optional[AuthState] = current_app.config.get("AUTH")
    if state is None or request.path in OPEN_PATHS or request.path in TOKEN_PATHS or _is_logged_in(state):
        return None
    if request.path.startswith("/_") or request.method != "GET":
        return jsonify({"error": "authentication required"}), 401
    target = request.full_path.rstrip("?")
    return redirect("/login?next=" + quote(target, safe=""))


def _render_login(error: Optional[str], next_url: str, status: int = 200):
    return render_template_string(_LOGIN_PAGE, error=error, next=next_url), status


def _login_view():
    state: Optional[AuthState] = current_app.config.get("AUTH")
    if state is None:
        return redirect("/")
    if request.method == "GET":
        next_url = safe_next_url(request.args.get("next"))
        if _is_logged_in(state):
            return redirect(next_url)
        return _render_login(None, next_url)

    next_url = safe_next_url(request.form.get("next"))
    address = request.remote_addr or "unknown"
    if state.limiter.is_locked(address):
        return _render_login("Too many failed attempts. Try again in 15 minutes.", next_url, 429)
    username = request.form.get("username", "")
    password = request.form.get("password", "")
    # Evaluate both checks every time so the response time does not reveal which one failed.
    user_ok = hmac.compare_digest(username.encode(), state.config.username.encode())
    password_ok = check_password_hash(state.config.password_hash, password)
    if not (user_ok and password_ok):
        state.limiter.record_failure(address)
        return _render_login("Wrong username or password.", next_url, 401)
    state.limiter.reset(address)
    session.clear()  # new session on every login
    session["user"] = state.config.username
    session["fp"] = state.config.fingerprint
    session.permanent = True
    return redirect(next_url)


def _logout_view():
    session.clear()
    return redirect("/login" if current_app.config.get("AUTH") else "/")


def init_auth(server: Flask, env: Mapping[str, str], clock: Callable[[], float] = time.monotonic) -> Optional[AuthConfig]:
    """Install the login on a Flask app. Call before other before_request hooks, so a visitor
    who is not logged in never reaches them."""
    config = load_auth_config(env)
    server.config["AUTH"] = AuthState(config, clock) if config else None
    server.add_url_rule("/login", "login", _login_view, methods=["GET", "POST"])
    server.add_url_rule("/logout", "logout", _logout_view, methods=["GET"])
    server.before_request(_guard)
    if config:
        server.secret_key = config.secret_key
        server.config.update(
            SESSION_COOKIE_HTTPONLY=True,
            SESSION_COOKIE_SAMESITE="Lax",
            SESSION_COOKIE_SECURE=config.production,
            PERMANENT_SESSION_LIFETIME=timedelta(days=SESSION_DAYS),
        )
        if config.production:
            # One trusted reverse proxy (Caddy): use the visitor address it forwards, so the
            # lockout applies per visitor and not to the proxy as a whole.
            server.wsgi_app = ProxyFix(server.wsgi_app, x_for=1)
    return config
