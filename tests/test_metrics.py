"""Prometheus metrics: GET /metrics for the local scraper, never for the public."""
import os
import time
from unittest.mock import patch

import pytest
from flask import Flask
from prometheus_client import CollectorRegistry

from expense_tracker_agent import db, fallback, metrics


def value(registry, name, labels=None):
    return registry.get_sample_value(name, labels or {})


@pytest.fixture
def reg():
    return CollectorRegistry()


@pytest.fixture
def m(reg, tmp_path):
    return metrics.Metrics(reg, backup_dir=tmp_path)


def client(m):
    server = Flask(__name__)
    metrics.init_metrics(server, m)
    return server.test_client()


def test_metrics_endpoint_serves_prometheus_text(m):
    m.chat_reply("gemini")
    response = client(m).get("/metrics")
    assert response.status_code == 200
    assert response.mimetype == "text/plain"
    assert b'expenseai_chat_replies_total{provider="gemini"} 1.0' in response.data


def test_metrics_hidden_when_request_came_through_the_proxy(m):
    # Caddy adds X-Forwarded-For; the local scraper does not. The public must never see this.
    response = client(m).get("/metrics", headers={"X-Forwarded-For": "203.0.113.9"})
    assert response.status_code == 404
    assert b"expenseai" not in response.data


def test_provider_counter_counts_each_provider(m, reg):
    m.chat_reply("gemini")
    m.chat_reply("groq")
    m.chat_reply("groq")
    m.chat_reply("offline")
    assert value(reg, "expenseai_chat_replies_total", {"provider": "gemini"}) == 1
    assert value(reg, "expenseai_chat_replies_total", {"provider": "groq"}) == 2
    assert value(reg, "expenseai_chat_replies_total", {"provider": "offline"}) == 1


def test_unknown_provider_is_refused_so_labels_stay_bounded(m):
    with pytest.raises(ValueError):
        m.chat_reply("some user text")


def test_request_timer_records_the_route(m, reg):
    with m.timed("chat"):
        pass
    assert value(reg, "expenseai_request_seconds_count", {"route": "chat"}) == 1
    with pytest.raises(ValueError):
        with m.timed("/anything?user=input"):
            pass


def test_expenses_added_counts_by_source_and_collapses_unknown_sources(m, reg):
    m.expense_added("apple_pay")
    m.expense_added("something_new")
    assert value(reg, "expenseai_expenses_added_total", {"source": "apple_pay"}) == 1
    assert value(reg, "expenseai_expenses_added_total", {"source": "other"}) == 1


def test_duplicate_counter(m, reg):
    m.duplicate_blocked()
    assert value(reg, "expenseai_duplicate_blocked_total") == 1


def test_last_backup_is_newest_expenses_backup_file_time(m, reg, tmp_path):
    old = tmp_path / "expenses_2026-12-01.db"
    new = tmp_path / "expenses_2026-12-02.db"
    other = tmp_path / "trips_2026-12-09.db"
    for f in (old, new, other):
        f.write_text("x")
    os.utime(old, (1000, 1000))
    os.utime(new, (2000, 2000))
    os.utime(other, (9000, 9000))   # trips backups must not count
    assert value(reg, "expenseai_newest_backup_file_timestamp") == 2000


def test_last_backup_is_zero_without_any_backup(m, reg):
    assert value(reg, "expenseai_newest_backup_file_timestamp") == 0


# --- wiring: the real code paths feed the module-level metrics ---

def _count(name, labels=None):
    return metrics.REGISTRY.get_sample_value(name, labels or {}) or 0


def test_inserting_an_expense_counts_its_source():
    before = _count("expenseai_expenses_added_total", {"source": "manual"})
    db.insert_expense(1.0, "Other", "metrics test", date="2026-01-01", source="manual")
    assert _count("expenseai_expenses_added_total", {"source": "manual"}) == before + 1


def test_offline_save_counts_offline_provider():
    before = _count("expenseai_chat_replies_total", {"provider": "offline"})
    with patch("expense_tracker_agent.fallback.backup_llm.extract_expense_with_reason",
               return_value=(None, "not configured")), \
         patch("expense_tracker_agent.fallback.expense_exists", return_value=False):
        fallback.save_offline("3,50 Metrics Test Bakery")
    assert _count("expenseai_chat_replies_total", {"provider": "offline"}) == before + 1


def test_caddy_blocks_metrics_before_the_proxy():
    from pathlib import Path
    text = Path(__file__).resolve().parent.parent.joinpath("Caddyfile").read_text()
    assert "path /metrics" in text and "respond @metrics 404" in text
    assert text.index("respond @metrics 404") < text.index("reverse_proxy")


def test_real_app_serves_metrics_without_login_but_not_through_the_proxy(real_app):
    c = real_app.server.test_client()
    assert c.get("/metrics").status_code == 200
    assert c.get("/metrics", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 404


def test_duplicate_in_chat_tool_counts():
    from expense_tracker_agent import tools
    before = _count("expenseai_duplicate_blocked_total")
    tools.add_expense(2.5, "metrics dup", "Groceries", "Dupmetrics Shop", "2026-01-02")
    tools.add_expense(2.5, "metrics dup", "Groceries", "Dupmetrics Shop", "2026-01-02")
    assert _count("expenseai_duplicate_blocked_total") == before + 1


def test_shortcut_counts_gemini_reply_and_times_the_request():
    from expense_tracker_agent import shortcut
    before = _count("expenseai_chat_replies_total", {"provider": "gemini"})
    timed_before = _count("expenseai_request_seconds_count", {"route": "api_expense"})
    server = Flask(__name__)
    shortcut.init_shortcut_api(server, {"API_TOKEN": "t" * 48})
    with patch("expense_tracker_agent.shortcut.agent_bridge.chat_once", return_value="ok"):
        server.test_client().post("/api/expense", json={"text": "1 nothing"},
                                  headers={"Authorization": "Bearer " + "t" * 48})
    assert _count("expenseai_chat_replies_total", {"provider": "gemini"}) == before + 1
    assert _count("expenseai_request_seconds_count", {"route": "api_expense"}) == timed_before + 1


def test_backup_ai_save_counts_groq_provider():
    from expense_tracker_agent.offline_rules import parse_expense_text
    parsed = parse_expense_text("4,20 Groqmetrics Cafe", selected_date="2026-01-03")
    before = _count("expenseai_chat_replies_total", {"provider": "groq"})
    with patch("expense_tracker_agent.fallback.backup_llm.extract_expense_with_reason",
               return_value=(parsed, None)), \
         patch("expense_tracker_agent.fallback.expense_exists", return_value=False):
        fallback.save_offline("4,20 Groqmetrics Cafe", "2026-01-03")
    assert _count("expenseai_chat_replies_total", {"provider": "groq"}) == before + 1


# --- review fixes ---

def test_metrics_response_has_one_prometheus_content_type(m):
    response = client(m).get("/metrics")
    from prometheus_client import CONTENT_TYPE_LATEST
    assert response.headers.getlist("Content-Type") == [CONTENT_TYPE_LATEST]


def test_recurring_and_reviewed_sources_have_their_own_label(m, reg):
    m.expense_added("recurring")
    m.expense_added("chat_reviewed")
    assert value(reg, "expenseai_expenses_added_total", {"source": "recurring"}) == 1
    assert value(reg, "expenseai_expenses_added_total", {"source": "chat_reviewed"}) == 1
    assert value(reg, "expenseai_expenses_added_total", {"source": "other"}) is None


def test_recurring_occurrence_is_counted_once_and_a_repeat_is_not():
    before = _count("expenseai_expenses_added_total", {"source": "recurring"})
    rid = 987654
    assert db.insert_recurring_occurrence(rid, 9.0, "Other", "metrics rec", None, "2026-01-05")
    assert not db.insert_recurring_occurrence(rid, 9.0, "Other", "metrics rec", None, "2026-01-05")
    assert _count("expenseai_expenses_added_total", {"source": "recurring"}) == before + 1


def test_shortcut_counts_gemini_when_it_saved_a_row_and_then_failed():
    from expense_tracker_agent import shortcut, tools
    before = _count("expenseai_chat_replies_total", {"provider": "gemini"})

    def saves_then_fails(message):
        tools.add_expense(3.3, "gem", "Groceries", "Gemfail Shop", "2026-01-06")
        raise RuntimeError("timeout")

    with patch("expense_tracker_agent.shortcut.agent_bridge.chat_once", side_effect=saves_then_fails):
        result = shortcut.add_from_text("3,30 Gemfail Shop")
    assert result["status"] == "added"
    assert _count("expenseai_chat_replies_total", {"provider": "gemini"}) == before + 1


# --- optional METRICS_TOKEN ---

TOKEN = "m" * 40


def token_client(m, env):
    server = Flask(__name__)
    metrics.init_metrics(server, m, env)
    return server.test_client()


def test_without_a_token_the_local_scraper_needs_none(m):
    assert token_client(m, {}).get("/metrics").status_code == 200


def test_with_a_token_the_scraper_must_send_it(m):
    c = token_client(m, {"METRICS_TOKEN": TOKEN})
    assert c.get("/metrics").status_code == 401
    assert c.get("/metrics", headers={"Authorization": "Bearer wrong" + "x" * 30}).status_code == 401
    assert c.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200


def test_token_does_not_open_the_proxy_block(m):
    c = token_client(m, {"METRICS_TOKEN": TOKEN})
    response = c.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}",
                                          "X-Forwarded-For": "203.0.113.9"})
    assert response.status_code == 404


def test_a_short_token_is_refused_at_start(m):
    with pytest.raises(metrics.MetricsConfigError):
        token_client(m, {"METRICS_TOKEN": "short"})
