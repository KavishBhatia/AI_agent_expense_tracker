# charts.py
from datetime import datetime as _dt, timedelta as _td

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.graph_objects import Figure

from expense_tracker_agent.db import fetch_expense_items, fetch_expenses


def _week_start(iso_week: str):
    """Return the Monday date for an ISO week string like '2026-W03'."""
    return _dt.strptime(iso_week + "-1", "%G-W%V-%u").date()


def _week_label(iso_week: str) -> str:
    """Convert '2026-W03' to '12.01 Mon – 18.01 Sun'."""
    monday = _week_start(iso_week)
    sunday = monday + _td(days=6)
    return (
        f"{monday.day}.{monday.strftime('%m')} {monday.strftime('%a')}"
        f" – {sunday.day}.{sunday.strftime('%m')} {sunday.strftime('%a')}"
    )


def _add_month_separators(fig, iso_weeks: list) -> None:
    """Add faint dotted vlines with month labels wherever weeks cross a month boundary."""
    months = [_week_start(w).month for w in iso_weeks]
    for i in range(1, len(months)):
        if months[i] != months[i - 1]:
            month_name = _week_start(iso_weeks[i]).strftime("%b")
            fig.add_vline(x=i - 0.5, line_dash="dot",
                          line_color="rgba(100,100,100,0.25)", line_width=1.5)
            fig.add_annotation(
                x=i - 0.5, y=1, yref="paper",
                text=month_name,
                showarrow=False,
                font=dict(size=10, color="rgba(100,100,100,0.6)"),
                xanchor="left", yanchor="top",
                bgcolor="rgba(255,255,255,0)",
            )


def kpi_stats(start_date: str, end_date: str, include_recurring: bool = True) -> dict:
    rows = fetch_expenses(start_date, end_date, include_recurring)
    total = sum(r["amount"] for r in rows)
    count = len(rows)
    if rows:
        dates = sorted({r["date"] for r in rows})
        days = max(len(dates), 1)
        avg = total / days
    else:
        avg = 0.0
    return {"total": total, "count": count, "avg_per_day": avg}


def monthly_trend_data(start_date: str = None, end_date: str = None,
                       include_recurring: bool = True) -> pd.DataFrame:
    rows = fetch_expenses(start_date, end_date, include_recurring)
    if not rows:
        return pd.DataFrame(columns=["month", "total"])
    df = pd.DataFrame(rows)
    df["month"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m")
    return df.groupby("month")["amount"].sum().reset_index().rename(columns={"amount": "total"})


def category_breakdown_data(start_date: str, end_date: str,
                            include_recurring: bool = True) -> pd.DataFrame:
    rows = fetch_expenses(start_date, end_date, include_recurring)
    if not rows:
        return pd.DataFrame(columns=["category", "total"])
    df = pd.DataFrame(rows)
    return df.groupby("category")["amount"].sum().reset_index().rename(columns={"amount": "total"})


def weekly_bar_data(start_date: str, end_date: str, include_recurring: bool = True) -> pd.DataFrame:
    rows = fetch_expenses(start_date, end_date, include_recurring)
    if not rows:
        return pd.DataFrame(columns=["week", "total"])
    df = pd.DataFrame(rows)
    df["week"] = pd.to_datetime(df["date"]).dt.strftime("%G-W%V")
    return df.groupby("week")["amount"].sum().reset_index().rename(columns={"amount": "total"})


def top_merchants_data(start_date: str, end_date: str, n: int = 10,
                       include_recurring: bool = True) -> pd.DataFrame:
    rows = fetch_expenses(start_date, end_date, include_recurring)
    if not rows:
        return pd.DataFrame(columns=["merchant", "total"])
    df = pd.DataFrame(rows)
    df = df[df["merchant"].notna() & (df["merchant"] != "")]
    if df.empty:
        return pd.DataFrame(columns=["merchant", "total"])
    return (
        df.groupby("merchant")["amount"].sum()
        .reset_index()
        .rename(columns={"amount": "total"})
        .sort_values("total", ascending=False)
        .head(n)
    )


_GROCERY_DRUGSTORE_MERCHANTS = {"edeka", "lidl", "aldi", "netto", "dm", "müller", "muller",
                                 "rossmann", "kaufland"}


def sub_expense_breakdown_data(start_date: str, end_date: str,
                               include_recurring: bool = True) -> pd.DataFrame:
    expenses = fetch_expenses(start_date, end_date, include_recurring)
    rows = [
        {"merchant": e["merchant"], "category": e["category"], "amount": e["amount"]}
        for e in expenses
        if e.get("merchant") and e["merchant"].strip().lower() in _GROCERY_DRUGSTORE_MERCHANTS
    ]
    if not rows:
        return pd.DataFrame(columns=["merchant", "category", "amount"])
    df = pd.DataFrame(rows)
    return df.groupby(["merchant", "category"], as_index=False)["amount"].sum()


def heatmap_data(start_date: str, end_date: str, include_recurring: bool = True) -> pd.DataFrame:
    rows = fetch_expenses(start_date, end_date, include_recurring)
    if not rows:
        return pd.DataFrame(columns=["date", "total"])
    df = pd.DataFrame(rows)
    return df.groupby("date")["amount"].sum().reset_index().rename(columns={"amount": "total"})


# --- Figure builders ---

def fig_monthly_trend(start_date: str = None, end_date: str = None,
                      include_recurring: bool = True) -> Figure:
    from datetime import date as _date
    rows = fetch_expenses(start_date, end_date, include_recurring)
    if not rows:
        return go.Figure().add_annotation(text="No data yet", showarrow=False)

    # Use daily bars for ranges ≤ 45 days, monthly line otherwise
    if start_date and end_date:
        days_range = (_date.fromisoformat(end_date) - _date.fromisoformat(start_date)).days
    else:
        days_range = 999

    df = pd.DataFrame(rows)
    if days_range <= 45:
        # Sort by ISO date (YYYY-MM-DD), display as DD/MM/YYYY
        grouped = (df.groupby("date")["amount"].sum()
                   .reset_index()
                   .rename(columns={"amount": "total"})
                   .sort_values("date"))
        grouped["period"] = pd.to_datetime(grouped["date"]).dt.strftime("%d/%m/%Y")
        title, xlabel = "Daily Spending", "Date"
        fig = px.bar(grouped, x="period", y="total",
                     labels={"period": xlabel, "total": "€ Spent"}, title=title,
                     color_discrete_sequence=["#0d9488"])
    else:
        # Sort by ISO month (YYYY-MM), display as MM/YYYY
        df["sort_key"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m")
        grouped = (df.groupby("sort_key")["amount"].sum()
                   .reset_index()
                   .rename(columns={"amount": "total"})
                   .sort_values("sort_key"))
        grouped["period"] = pd.to_datetime(grouped["sort_key"]).dt.strftime("%m/%Y")
        title, xlabel = "Monthly Spending Trend", "Month"
        fig = px.line(grouped, x="period", y="total", markers=True,
                      labels={"period": xlabel, "total": "€ Spent"}, title=title,
                      color_discrete_sequence=["#0d9488"])
    fig.update_xaxes(type="category")
    return fig


def fig_category_donut(start_date: str, end_date: str, include_recurring: bool = True) -> Figure:
    df = category_breakdown_data(start_date, end_date, include_recurring)
    if df.empty:
        return go.Figure().add_annotation(text="No data yet", showarrow=False)
    return px.pie(df, names="category", values="total", hole=0.45,
                  title="Spending by Category",
                  color_discrete_sequence=["#0d9488", "#3b82f6", "#f59e0b", "#8b5cf6", "#ef4444", "#84cc16", "#f97316"])


def fig_weekly_bar(start_date: str, end_date: str, include_recurring: bool = True) -> Figure:
    df = weekly_bar_data(start_date, end_date, include_recurring)
    if df.empty:
        return go.Figure().add_annotation(text="No data yet", showarrow=False)
    df["label"] = df["week"].apply(_week_label)
    fig = px.bar(df, x="label", y="total",
                 labels={"label": "Week", "total": "€ Spent"},
                 title="Weekly Spending",
                 color_discrete_sequence=["#0d9488"])
    fig.update_xaxes(type="category")
    _add_month_separators(fig, df["week"].tolist())
    return fig


def fig_top_merchants(start_date: str, end_date: str, include_recurring: bool = True) -> Figure:
    df = top_merchants_data(start_date, end_date, include_recurring=include_recurring)
    if df.empty:
        return go.Figure().add_annotation(text="No data yet", showarrow=False)
    return px.bar(df.sort_values("total"), x="total", y="merchant",
                  orientation="h",
                  labels={"total": "€ Spent", "merchant": ""},
                  title="Top Merchants",
                  color_discrete_sequence=["#0d9488"])


def fig_sub_expense_breakdown(start_date: str, end_date: str,
                              include_recurring: bool = True) -> Figure:
    df = sub_expense_breakdown_data(start_date, end_date, include_recurring)
    if df.empty:
        return go.Figure().add_annotation(text="No grocery/drugstore data yet", showarrow=False)
    fig = px.bar(df, x="merchant", y="amount", color="category",
                 title="Grocery & Drugstore Spending by Category",
                 labels={"amount": "€", "merchant": "Store"},
                 color_discrete_sequence=["#0d9488", "#3b82f6", "#f59e0b", "#8b5cf6", "#ef4444", "#84cc16", "#f97316"])
    fig.update_layout(xaxis_tickangle=-30)
    return fig


def fig_weekly_groceries_trend(start_date: str, end_date: str,
                               include_recurring: bool = True) -> Figure:
    import numpy as np
    rows = fetch_expenses(start_date, end_date, include_recurring)
    if not rows:
        return go.Figure().add_annotation(text="No data yet", showarrow=False)
    df = pd.DataFrame(rows)
    df = df[df["category"] == "Groceries"]
    if df.empty:
        return go.Figure().add_annotation(text="No grocery data in this period", showarrow=False)
    df["sort_key"] = pd.to_datetime(df["date"]).dt.strftime("%G-W%V")
    weekly = (
        df.groupby("sort_key")["amount"].sum()
        .reset_index()
        .rename(columns={"amount": "total", "sort_key": "week"})
        .sort_values("week")
    )
    weekly["label"] = weekly["week"].apply(_week_label)
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=weekly["label"], y=weekly["total"],
        mode="markers",
        name="Weekly total",
        marker=dict(color="#0d9488", size=9),
    ))
    # A trend line needs at least two weekly points (np.polyfit fails on a single point).
    if len(weekly) >= 2:
        x_idx = list(range(len(weekly)))
        m, b = np.polyfit(x_idx, weekly["total"].values, 1)
        fig.add_trace(go.Scatter(
            x=weekly["label"], y=[m * xi + b for xi in x_idx],
            mode="lines",
            name="Trend",
            line=dict(color="#f59e0b", dash="dash", width=2),
        ))
    fig.update_layout(
        title="Weekly Grocery Spending",
        xaxis=dict(title="Week", type="category"),
        yaxis_title="€ Spent",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    _add_month_separators(fig, weekly["week"].tolist())
    return fig


def fig_heatmap(start_date: str, end_date: str, include_recurring: bool = True) -> Figure:
    df = heatmap_data(start_date, end_date, include_recurring)
    if df.empty:
        return go.Figure().add_annotation(text="No data yet", showarrow=False)
    df["date_obj"] = pd.to_datetime(df["date"])
    df["weekday"] = df["date_obj"].dt.day_name()
    df["week"] = df["date_obj"].dt.strftime("%G-W%V")
    pivot = df.pivot_table(index="weekday", columns="week", values="total", aggfunc="sum")
    day_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    pivot = pivot.reindex([d for d in day_order if d in pivot.index])
    pivot.columns = [_week_label(w) for w in pivot.columns]
    return px.imshow(pivot, color_continuous_scale="Teal",
                     title="Daily Spending Heatmap",
                     labels={"color": "€ Spent"})
