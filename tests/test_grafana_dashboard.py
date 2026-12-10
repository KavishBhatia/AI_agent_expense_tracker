"""The Grafana dashboard file: valid JSON, queries only use metrics the app really exposes, no stack details."""
import json
import re
from pathlib import Path

from expense_tracker_agent import metrics

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "docs" / "grafana" / "expenseai-dashboard.json"
DASHBOARD = json.loads(PATH.read_text())
PANELS = [p for p in DASHBOARD["panels"] if p["type"] != "row"]


def exposed_metric_names():
    names = set()
    for family in metrics.REGISTRY.collect():
        if family.type == "counter":
            names |= {family.name + "_total", family.name + "_created"}
        elif family.type == "histogram":
            names |= {family.name + s for s in ("_bucket", "_count", "_sum", "_created")}
        else:
            names.add(family.name)
    return names


def exprs():
    return [t["expr"] for p in PANELS for t in p["targets"]]


def test_dashboard_has_a_title_and_a_stable_uid_so_reimport_replaces_it():
    assert DASHBOARD["title"] == "ExpenseAI"
    assert DASHBOARD["uid"] == "expenseai-overview"


def test_every_panel_has_a_title_a_unique_id_and_a_query():
    assert len({p["id"] for p in PANELS}) == len(PANELS)
    for p in PANELS:
        assert p["title"].strip()
        assert p["targets"]


def test_every_metric_in_every_query_is_one_the_app_exposes():
    allowed = exposed_metric_names() | {"up"}
    used = {m for e in exprs() for m in re.findall(r"\b(?:expenseai_[a-z_]+|up)\b", e)}
    assert used, "no metrics found in queries"
    assert used <= allowed, sorted(used - allowed)


def test_the_dashboard_covers_what_we_wanted_to_see():
    joined = " ".join(exprs())
    for needle in ("expenseai_chat_replies_total", "expenseai_request_seconds_bucket",
                   "expenseai_expenses_added_total", "expenseai_duplicate_blocked_total",
                   "expenseai_newest_backup_file_timestamp", 'up{job="expenseai"}'):
        assert needle in joined, needle


def test_datasource_is_a_variable_so_it_imports_into_any_grafana():
    assert any(v["name"] == "datasource" and v["type"] == "datasource" and v["query"] == "prometheus"
               for v in DASHBOARD["templating"]["list"])
    for p in PANELS:
        assert p["datasource"]["uid"] == "${datasource}"
        for t in p["targets"]:
            assert t["datasource"]["uid"] == "${datasource}"


def test_file_has_no_stack_name_user_id_or_token():
    text = PATH.read_text()
    for bad in ("grafana.net", "cosmicdahlia", "3844079", "glc_"):
        assert bad not in text


def test_guide_tells_how_to_import_the_dashboard_file():
    guide = (ROOT / "docs" / "deploy-oracle.md").read_text()
    assert "docs/grafana/expenseai-dashboard.json" in guide
