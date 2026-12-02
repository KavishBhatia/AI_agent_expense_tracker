# tests/test_charts.py
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import expense_tracker_agent.db as db_module
from expense_tracker_agent.db import init_db, insert_expense, insert_expense_item
from expense_tracker_agent.charts import (
    category_breakdown_data,
    fig_weekly_groceries_trend,
    heatmap_data,
    kpi_stats,
    monthly_trend_data,
    sub_expense_breakdown_data,
    top_merchants_data,
    weekly_bar_data,
)


def _temp_db() -> Path:
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    os.unlink(f.name)
    return Path(f.name)


class BaseChartsTest(unittest.TestCase):
    def setUp(self):
        self.tmp_db = _temp_db()
        self.patcher = patch.object(db_module, "DB_PATH", self.tmp_db)
        self.patcher.start()
        init_db()

    def tearDown(self):
        self.patcher.stop()
        if self.tmp_db.exists():
            self.tmp_db.unlink()


class TestKpiStats(BaseChartsTest):
    def test_returns_zeros_with_no_data(self):
        stats = kpi_stats("2026-06-01", "2026-06-30")
        self.assertEqual(stats["total"], 0.0)
        self.assertEqual(stats["count"], 0)
        self.assertEqual(stats["avg_per_day"], 0.0)

    def test_counts_correctly(self):
        insert_expense(10.0, "Food", "lunch", date="2026-06-05")
        insert_expense(20.0, "Food", "dinner", date="2026-06-05")
        stats = kpi_stats("2026-06-01", "2026-06-30")
        self.assertAlmostEqual(stats["total"], 30.0)
        self.assertEqual(stats["count"], 2)


class TestMonthlyTrendData(BaseChartsTest):
    def test_groups_by_month(self):
        insert_expense(10.0, "Food", "a", date="2026-05-10")
        insert_expense(20.0, "Food", "b", date="2026-06-05")
        df = monthly_trend_data("2026-05-01", "2026-06-30")
        self.assertIn("month", df.columns)
        self.assertIn("total", df.columns)
        self.assertEqual(len(df), 2)


class TestCategoryBreakdownData(BaseChartsTest):
    def test_groups_by_category(self):
        insert_expense(10.0, "Food", "lunch", date="2026-06-01")
        insert_expense(20.0, "Groceries", "shop", date="2026-06-01")
        df = category_breakdown_data("2026-06-01", "2026-06-30")
        self.assertIn("category", df.columns)
        self.assertIn("total", df.columns)
        cats = list(df["category"])
        self.assertIn("Food", cats)
        self.assertIn("Groceries", cats)


class TestTopMerchantsData(BaseChartsTest):
    def test_ranks_by_total(self):
        insert_expense(50.0, "Groceries", "big shop", merchant="Edeka", date="2026-06-01")
        insert_expense(10.0, "Groceries", "small shop", merchant="Rewe", date="2026-06-02")
        df = top_merchants_data("2026-06-01", "2026-06-30")
        self.assertEqual(df.iloc[0]["merchant"], "Edeka")

    def test_excludes_null_merchants(self):
        insert_expense(10.0, "Food", "no merchant")
        df = top_merchants_data("2026-01-01", "2026-12-31")
        self.assertEqual(len(df), 0)


class TestSubExpenseBreakdownData(BaseChartsTest):
    def test_includes_whitelisted_merchants(self):
        insert_expense(10.0, "Groceries", "shop", merchant="Edeka", date="2026-06-01")
        insert_expense(5.0, "Personal Care", "soap", merchant="dm", date="2026-06-01")
        df = sub_expense_breakdown_data("2026-06-01", "2026-06-30")
        self.assertIn("Edeka", list(df["merchant"].unique()))
        self.assertIn("dm", list(df["merchant"].unique()))

    def test_excludes_non_whitelisted_merchants(self):
        insert_expense(5.0, "Food", "lunch", merchant="Bistro", date="2026-06-01")
        df = sub_expense_breakdown_data("2026-06-01", "2026-06-30")
        self.assertEqual(len(df), 0)

    def test_excludes_expenses_without_merchant(self):
        insert_expense(7.0, "Food", "no merchant", date="2026-06-01")
        df = sub_expense_breakdown_data("2026-01-01", "2026-12-31")
        self.assertEqual(len(df), 0)


class TestHeatmapData(BaseChartsTest):
    def test_sums_by_date(self):
        insert_expense(10.0, "Food", "a", date="2026-06-01")
        insert_expense(5.0, "Food", "b", date="2026-06-01")
        insert_expense(20.0, "Food", "c", date="2026-06-02")
        df = heatmap_data("2026-06-01", "2026-06-30")
        june1 = df[df["date"] == "2026-06-01"]["total"].values[0]
        self.assertAlmostEqual(june1, 15.0)


class TestWeeklyGroceriesTrendFigure(BaseChartsTest):
    START, END = "2026-06-01", "2026-06-30"

    @staticmethod
    def _names(fig):
        return [t.name for t in fig.data]

    def test_single_week_does_not_crash_and_has_no_trend_line(self):
        # a trend line cannot be fitted through one point (np.polyfit raised LinAlgError:
        # "SVD did not converge", which the dashboard showed as "Chart error")
        insert_expense(30.0, "Groceries", "shop", date="2026-06-10")
        fig = fig_weekly_groceries_trend(self.START, self.END)
        self.assertEqual(self._names(fig), ["Weekly total"])
        self.assertEqual(list(fig.data[0].y), [30.0])

    def test_several_expenses_in_one_week_are_still_one_point(self):
        insert_expense(10.0, "Groceries", "a", date="2026-06-08")
        insert_expense(15.0, "Groceries", "b", date="2026-06-12")
        fig = fig_weekly_groceries_trend(self.START, self.END)
        self.assertEqual(self._names(fig), ["Weekly total"])
        self.assertEqual(list(fig.data[0].y), [25.0])

    def test_two_weeks_draw_a_trend_line_through_both_points(self):
        insert_expense(10.0, "Groceries", "w1", date="2026-06-02")
        insert_expense(30.0, "Groceries", "w2", date="2026-06-10")
        fig = fig_weekly_groceries_trend(self.START, self.END)
        self.assertEqual(self._names(fig), ["Weekly total", "Trend"])
        self.assertEqual([round(v, 6) for v in fig.data[1].y], [10.0, 30.0])

    def test_trend_line_follows_the_weekly_totals(self):
        for day, amount in (("2026-06-02", 10.0), ("2026-06-09", 20.0), ("2026-06-16", 30.0)):
            insert_expense(amount, "Groceries", "w", date=day)
        fig = fig_weekly_groceries_trend(self.START, self.END)
        self.assertEqual(list(fig.data[0].y), [10.0, 20.0, 30.0])
        self.assertEqual([round(v, 6) for v in fig.data[1].y], [10.0, 20.0, 30.0])

    def test_only_groceries_are_counted(self):
        insert_expense(10.0, "Groceries", "g", date="2026-06-02")
        insert_expense(99.0, "Food & Dining", "not groceries", date="2026-06-02")
        fig = fig_weekly_groceries_trend(self.START, self.END)
        self.assertEqual(list(fig.data[0].y), [10.0])

    def test_no_expenses_and_no_groceries_show_their_messages(self):
        self.assertEqual(fig_weekly_groceries_trend(self.START, self.END).layout.annotations[0].text,
                         "No data yet")
        insert_expense(99.0, "Food & Dining", "x", date="2026-06-02")
        self.assertEqual(fig_weekly_groceries_trend(self.START, self.END).layout.annotations[0].text,
                         "No grocery data in this period")
