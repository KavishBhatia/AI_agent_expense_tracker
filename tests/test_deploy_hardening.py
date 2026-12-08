"""Deploy files: login can't be switched off by a missing .env line, security headers, log rotation, timezone."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
CADDY = (ROOT / "Caddyfile").read_text()
CADDY_CODE = "\n".join(l for l in CADDY.splitlines() if not l.lstrip().startswith("#"))


def app_env():
    return COMPOSE["services"]["app"]["environment"]


class TestFailClosedAuth:
    def test_compose_forces_production_so_the_app_cannot_start_without_login(self):
        assert app_env()["APP_ENV"] == "production"


class TestTimezone:
    def test_app_runs_in_berlin_time_so_today_is_right_after_midnight(self):
        assert app_env()["TZ"] == "Europe/Berlin"

    def test_image_has_timezone_data(self):
        df = (ROOT / "Dockerfile").read_text()
        assert "tzdata" in df


class TestCaddyHeaders:
    def test_hsts_one_year_without_preload(self):
        m = re.search(r"Strict-Transport-Security\s+\"?([^\"\n]+)", CADDY_CODE)
        assert m and "max-age=31536000" in m.group(1)
        assert "preload" not in m.group(1)

    def test_nosniff(self):
        assert re.search(r"X-Content-Type-Options\s+\"?nosniff", CADDY_CODE)

    def test_referrer_policy(self):
        assert re.search(r"Referrer-Policy\s+\"?strict-origin-when-cross-origin", CADDY_CODE)

    def test_no_framing(self):
        assert re.search(r"X-Frame-Options\s+\"?DENY", CADDY_CODE)

    def test_server_header_removed(self):
        assert re.search(r"-Server\b", CADDY_CODE)

    def test_no_strict_csp_that_would_break_dash(self):
        assert "Content-Security-Policy" not in CADDY_CODE

    def test_request_body_limit_set_but_big_enough_for_base64_uploads(self):
        m = re.search(r"request_body\s*\{[^}]*max_size\s+(\d+)\s*MB", CADDY_CODE, re.S)
        assert m and 20 <= int(m.group(1)) <= 50


class TestLogRotation:
    def test_both_services_rotate_logs(self):
        for name in ("app", "caddy"):
            log = COMPOSE["services"][name]["logging"]
            assert log["driver"] == "json-file"
            assert log["options"]["max-size"] == "10m"
            assert str(log["options"]["max-file"]) == "3"
