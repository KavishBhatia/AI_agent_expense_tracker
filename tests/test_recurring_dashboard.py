# tests/test_recurring_dashboard.py
"""The dashboard hides recurring expenses by default so everyday spending stays readable."""
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import dash
import dash_bootstrap_components as dbc
from dash import html

import expense_tracker_agent.db as db_module
from expense_tracker_agent import charts
from expense_tracker_agent.db import fetch_expenses, init_db, insert_expense
from pages import dashboard

D = "2026-06-10"
START, END = "2026-06-01", "2026-06-30"


def _temp_db() -> Path:
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    os.unlink(f.name)
    return Path(f.name)


def _text(node) -> str:
    if node is None:
        return ""
    if isinstance(node, (str, int, float)):
        return str(node)
    if isinstance(node, (list, tuple)):
        return " ".join(_text(n) for n in node)
    return _text(getattr(node, "children", None))


def _find(node, predicate, found=None):
    found = [] if found is None else found
    if isinstance(node, (list, tuple)):
        for n in node:
            _find(n, predicate, found)
    elif node is not None and not isinstance(node, (str, int, float)):
        if predicate(node):
            found.append(node)
        _find(getattr(node, "children", None), predicate, found)
    return found


class DbCase(unittest.TestCase):
    def setUp(self):
        self.tmp_db = _temp_db()
        patcher = patch.object(db_module, "DB_PATH", self.tmp_db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.tmp_db.exists() and self.tmp_db.unlink())
        init_db()
        # a normal groceries expense at Edeka and a recurring rent-like one on the same day
        insert_expense(30.0, "Groceries", "weekly shop", merchant="Edeka", date=D, source="ai_chat")
        insert_expense(800.0, "Housing & Utilities", "Rent", merchant="Landlord", date=D,
                       source="recurring")
        # a recurring item in the groceries category and a drugstore merchant, for the chart filters
        insert_expense(12.0, "Groceries", "Delivery", merchant="Lidl", date="2026-06-11",
                       source="recurring")


class TestFetchExpensesFilter(DbCase):
    def test_default_includes_recurring(self):
        self.assertEqual(sorted(r["description"] for r in fetch_expenses()),
                         ["Delivery", "Rent", "weekly shop"])

    def test_include_recurring_false_excludes_only_recurring_rows(self):
        rows = fetch_expenses(include_recurring=False)
        self.assertEqual([r["description"] for r in rows], ["weekly shop"])

    def test_filter_combines_with_dates(self):
        self.assertEqual(fetch_expenses("2026-06-11", END, include_recurring=False), [])
        self.assertEqual([r["description"] for r in fetch_expenses("2026-06-11", END)],
                         ["Delivery"])

    def test_other_sources_are_never_filtered(self):
        for source in ("manual", "ai_chat", "csv_import", "receipt_scan", "chat_offline",
                       "chat_backup_ai", "chat_reviewed"):
            insert_expense(1.0, "Groceries", f"via {source}", date="2026-06-20", source=source)
        rows = fetch_expenses("2026-06-20", "2026-06-20", include_recurring=False)
        self.assertEqual(len(rows), 7)


class TestChartDataRespectsTheFlag(DbCase):
    def test_kpi_stats(self):
        full = charts.kpi_stats(START, END)
        self.assertEqual((full["total"], full["count"]), (842.0, 3))
        everyday = charts.kpi_stats(START, END, include_recurring=False)
        self.assertEqual((everyday["total"], everyday["count"]), (30.0, 1))
        self.assertEqual(everyday["avg_per_day"], 30.0)

    def test_monthly_trend_data(self):
        self.assertEqual(charts.monthly_trend_data(START, END)["total"].tolist(), [842.0])
        self.assertEqual(charts.monthly_trend_data(START, END, include_recurring=False)["total"].tolist(), [30.0])

    def test_category_breakdown_data(self):
        full = dict(charts.category_breakdown_data(START, END).values.tolist())
        self.assertEqual(full, {"Groceries": 42.0, "Housing & Utilities": 800.0})
        everyday = dict(charts.category_breakdown_data(START, END, include_recurring=False).values.tolist())
        self.assertEqual(everyday, {"Groceries": 30.0})

    def test_weekly_bar_data(self):
        self.assertEqual(charts.weekly_bar_data(START, END)["total"].sum(), 842.0)
        self.assertEqual(charts.weekly_bar_data(START, END, include_recurring=False)["total"].sum(), 30.0)

    def test_top_merchants_data(self):
        self.assertEqual(set(charts.top_merchants_data(START, END)["merchant"]),
                         {"Edeka", "Landlord", "Lidl"})
        self.assertEqual(set(charts.top_merchants_data(START, END, include_recurring=False)["merchant"]),
                         {"Edeka"})

    def test_top_merchants_keeps_its_n_argument(self):
        self.assertEqual(len(charts.top_merchants_data(START, END, 1)), 1)
        self.assertEqual(len(charts.top_merchants_data(START, END, n=1, include_recurring=True)), 1)

    def test_sub_expense_breakdown_data(self):
        full = charts.sub_expense_breakdown_data(START, END)
        self.assertEqual(set(full["merchant"]), {"Edeka", "Lidl"})
        everyday = charts.sub_expense_breakdown_data(START, END, include_recurring=False)
        self.assertEqual(set(everyday["merchant"]), {"Edeka"})

    def test_heatmap_data(self):
        self.assertEqual(charts.heatmap_data(START, END)["total"].sum(), 842.0)
        self.assertEqual(charts.heatmap_data(START, END, include_recurring=False)["total"].sum(), 30.0)


class TestFiguresRespectTheFlag(DbCase):
    @staticmethod
    def _y_total(fig):
        return sum(sum(trace.y) for trace in fig.data if getattr(trace, "y", None) is not None)

    def test_daily_trend_bars(self):
        self.assertEqual(self._y_total(charts.fig_monthly_trend(START, "2026-06-14")), 842.0)
        self.assertEqual(self._y_total(
            charts.fig_monthly_trend(START, "2026-06-14", include_recurring=False)), 30.0)

    def test_monthly_trend_line(self):
        self.assertEqual(self._y_total(charts.fig_monthly_trend("2026-01-01", END)), 842.0)
        self.assertEqual(self._y_total(
            charts.fig_monthly_trend("2026-01-01", END, include_recurring=False)), 30.0)

    def test_donut_weekly_bar_merchants_sub_breakdown_and_heatmap(self):
        donut = charts.fig_category_donut(START, END, include_recurring=False)
        self.assertEqual(list(donut.data[0].labels), ["Groceries"])
        self.assertEqual(list(donut.data[0].values), [30.0])
        self.assertEqual(self._y_total(charts.fig_weekly_bar(START, END, include_recurring=False)), 30.0)
        self.assertEqual(list(charts.fig_top_merchants(START, END, include_recurring=False).data[0].y), ["Edeka"])
        sub = charts.fig_sub_expense_breakdown(START, END, include_recurring=False)
        self.assertEqual(set(sub.data[0].x), {"Edeka"})
        heat = charts.fig_heatmap(START, END, include_recurring=False)
        self.assertNotIn(800.0, [v for row in heat.data[0].z for v in row if v == v])

    def test_groceries_trend_ignores_recurring_groceries_when_hidden(self):
        # a second week of everyday groceries (the trend line needs at least two weekly points)
        insert_expense(20.0, "Groceries", "next week", merchant="Edeka", date="2026-06-18",
                       source="ai_chat")
        full = charts.fig_weekly_groceries_trend(START, END)
        self.assertEqual(sum(full.data[0].y), 30.0 + 12.0 + 20.0)
        hidden = charts.fig_weekly_groceries_trend(START, END, include_recurring=False)
        self.assertEqual(sum(hidden.data[0].y), 30.0 + 20.0)

    def test_nothing_left_shows_the_empty_message(self):
        # only recurring expenses in the period
        fig = charts.fig_monthly_trend("2026-06-11", "2026-06-12", include_recurring=False)
        self.assertEqual(fig.layout.annotations[0].text, "No data yet")


class TestDashboardWiring(DbCase):
    def test_layout_has_the_switch_off_by_default(self):
        (switch,) = _find(dashboard.layout, lambda n: getattr(n, "id", None) == "dash-include-recurring")
        self.assertFalse(switch.value)
        self.assertIn("recurring", switch.label.lower())

    def test_update_dashboard_hides_recurring_by_default(self):
        result = dashboard.update_dashboard("all_time", None)
        text = _text(html.Div(result[0]))
        self.assertIn("€30.00", text)
        self.assertNotIn("€842.00", text)

    def test_update_dashboard_with_the_switch_on_shows_everything(self):
        text = _text(html.Div(dashboard.update_dashboard("all_time", None, True)[0]))
        self.assertIn("€842.00", text)

    def test_the_flag_reaches_every_chart(self):
        for include in (False, True):
            with patch.object(dashboard.charts, "kpi_stats",
                              return_value={"total": 0, "count": 0, "avg_per_day": 0}) as kpi, \
                 patch.object(dashboard, "_safe_chart", wraps=dashboard._safe_chart) as safe:
                dashboard.update_dashboard("all_time", None, include)
            self.assertEqual(kpi.call_args.kwargs, {"include_recurring": include})
            self.assertEqual(safe.call_count, 7)
            for call in safe.call_args_list:
                self.assertEqual(call.kwargs, {"include_recurring": include})

    def test_switch_value_none_is_treated_as_off(self):
        text = _text(html.Div(dashboard.update_dashboard("all_time", None, None)[0]))
        self.assertIn("€30.00", text)


class TestDrillDownFollowsTheSwitch(DbCase):
    @staticmethod
    def _click(x):
        return {"points": [{"x": x}]}

    def test_day_view_hides_recurring_by_default_and_shows_it_when_on(self):
        hidden = _text(dashboard.show_day_detail(self._click("10/06/2026")))
        self.assertIn("weekly shop", hidden)
        self.assertNotIn("Rent", hidden)
        self.assertIn("1 transaction · €30.00 total", hidden)
        shown = _text(dashboard.show_day_detail(self._click("10/06/2026"), True))
        self.assertIn("Rent", shown)
        self.assertIn("2 transactions · €830.00 total", shown)

    def test_month_view_follows_the_switch_too(self):
        hidden = _text(dashboard.show_day_detail(self._click("06/2026")))
        self.assertNotIn("Rent", hidden)
        self.assertNotIn("Delivery", hidden)
        shown = _text(dashboard.show_day_detail(self._click("06/2026"), True))
        self.assertIn("Rent", shown)
        self.assertIn("Delivery", shown)

    def test_a_day_with_only_recurring_expenses_shows_the_empty_alert_when_hidden(self):
        result = dashboard.show_day_detail(self._click("11/06/2026"))
        self.assertIsInstance(result, dbc.Alert)
        self.assertIn("No transactions found for 11/06/2026", _text(result))
        self.assertIn("recurring", _text(result).lower())  # tells the user why

    def test_empty_day_without_any_expenses_has_no_recurring_hint(self):
        result = dashboard.show_day_detail(self._click("20/06/2026"))
        self.assertNotIn("recurring", _text(result).lower())


class TestBudgetsAlwaysCountRecurring(DbCase):
    def test_budget_bars_include_recurring_spending(self):
        text = _text(html.Div(dashboard._render_budget_bars(
            {"Housing & Utilities": 1000.0}, START, END)))
        self.assertIn("€800 / €1000", text)

    def test_budget_bars_do_not_depend_on_the_dashboard_switch(self):
        # the budget callback has no switch input: it always uses the full spending
        import inspect
        self.assertEqual(list(inspect.signature(dashboard.update_budget_section).parameters),
                         ["_budget_signal", "_expense_signal"])


if __name__ == "__main__":
    unittest.main()
