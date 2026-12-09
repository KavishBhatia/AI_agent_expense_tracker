# pages/dashboard.py
import calendar
import re
import time
from datetime import date, timedelta

import dash
import dash_bootstrap_components as dbc
from dash import ALL, Input, Output, State, callback, dcc, html

from expense_tracker_agent import charts
from expense_tracker_agent.db import delete_expense, fetch_expenses, get_all_budgets, restore_expense


def _fmt(iso: str) -> str:
    """Convert YYYY-MM-DD → DD/MM/YYYY for display."""
    try:
        y, m, d = iso.split("-")
        return f"{d}/{m}/{y}"
    except Exception:
        return iso


def _current_month_range() -> tuple[str, str]:
    today = date.today()
    return today.replace(day=1).isoformat(), today.isoformat()


def _render_budget_bars(budgets: dict[str, float], month_start: str, month_end: str) -> list:
    rows = fetch_expenses(month_start, month_end)
    spend_by_cat: dict[str, float] = {}
    for r in rows:
        spend_by_cat[r["category"]] = spend_by_cat.get(r["category"], 0.0) + r["amount"]

    if not budgets:
        return [html.P(
            "No budgets set. Go to Budgets to configure limits.",
            className="text-muted small",
        )]

    items = []
    for cat, limit in sorted(budgets.items()):
        spend = spend_by_cat.get(cat, 0.0)
        pct = (spend / limit * 100) if limit > 0 else 0.0
        bar_value = min(pct, 100)
        color = "success" if pct < 80 else ("warning" if pct < 100 else "danger")
        label = f"€{spend:.0f} / €{limit:.0f} · {pct:.0f}%"
        items.append(html.Div([
            html.Div([
                html.Span(cat, className="small fw-semibold"),
                html.Span(label, className="small text-muted ms-2"),
            ], className="d-flex justify-content-between mb-1"),
            dbc.Progress(
                value=bar_value, color=color,
                style={"height": "10px"}, className="mb-3",
            ),
        ]))
    return items

dash.register_page(__name__, path="/", name="Dashboard")

_PERIODS = {
    "last_14_days": "Last 14 Days",
    "this_month": "This Month",
    "last_month": "Last Month",
    "last_3_months": "Last 3 Months",
    "all_time": "All Time",
}


def _date_range(period: str) -> tuple:
    today = date.today()
    if period == "last_14_days":
        return (today - timedelta(days=13)).isoformat(), today.isoformat()
    if period == "this_month":
        return today.replace(day=1).isoformat(), today.isoformat()
    if period == "last_month":
        first_this = today.replace(day=1)
        last_prev = first_this - timedelta(days=1)
        return last_prev.replace(day=1).isoformat(), last_prev.isoformat()
    if period == "last_3_months":
        return (today - timedelta(days=90)).replace(day=1).isoformat(), today.isoformat()
    return None, None  # all_time


_TOAST_HIDDEN = {"position": "fixed", "bottom": "20px", "right": "20px",
                 "zIndex": 9999, "display": "none"}
_TOAST_VISIBLE = {**_TOAST_HIDDEN, "display": "block"}

# Note: expense-deleted-store, last-deleted-store, and undo-toast-container
# are defined in app.py so they persist across page navigation.

layout = html.Div([
    dbc.Row([
        dbc.Col(
            dbc.Select(
                id="period-select",
                options=[{"label": v, "value": k} for k, v in _PERIODS.items()],
                value="last_14_days",
                className="dash-period",
            ),
            xs=12, md="auto", className="mb-2 mb-md-0",
        ),
        dbc.Col(
            dbc.Switch(
                id="dash-include-recurring",
                label="Include recurring expenses",
                value=False,
            ),
            xs=12, md="auto", className="d-flex align-items-center",
        ),
        dbc.Col(
            html.Small("Rent, subscriptions and other recurring costs are hidden so everyday "
                       "spending stays readable. Budgets always count them.",
                       className="text-muted"),
            xs=12, md=True, className="d-flex align-items-center",
        ),
    ], className="mb-2 mb-md-4"),

    # Link to History page
    dbc.Row([
        dbc.Col(
            dbc.Button("→ View History", href="/history", color="link", size="sm",
                       className="ps-0 text-muted", style={"fontSize": "13px"}),
        ),
    ], className="mb-2 mb-md-4"),

    # KPI cards
    dbc.Row(id="kpi-cards", className="mb-4 g-3"),

    # Budget section (collapsible)
    dbc.Row(dbc.Col([
        dbc.Button(
            "Monthly Budgets ▶",
            id="budget-toggle-btn",
            color="link",
            className="p-0 mb-2 text-decoration-none fw-semibold",
            style={"color": "#0f766e", "fontSize": "1rem"},
            n_clicks=0,
        ),
        dbc.Collapse(
            html.Div(id="budget-section"),
            id="budget-collapse",
            is_open=False,
        ),
    ], md=12), className="mb-4"),

    # Charts row 1
    dbc.Row([
        dbc.Col(dcc.Graph(id="chart-trend", className="dash-graph"), md=8),
        dbc.Col(dcc.Graph(id="chart-donut", className="dash-graph"), md=4),
    ], className="mb-1"),

    # Day drill-down (appears when a bar is clicked)
    dbc.Row([
        dbc.Col(html.Div(id="day-drilldown"), md=8),
    ], className="mb-3"),

    # Charts row 2
    dbc.Row([
        dbc.Col(dcc.Graph(id="chart-weekly", className="dash-graph"), md=6),
        dbc.Col(dcc.Graph(id="chart-merchants", className="dash-graph"), md=6),
    ], className="mb-3"),

    # Charts row 3
    dbc.Row([
        dbc.Col(dcc.Graph(id="chart-sub-breakdown", className="dash-graph"), md=6),
        dbc.Col(dcc.Graph(id="chart-heatmap", className="dash-graph"), md=6),
    ], className="mb-3"),

    # Charts row 4
    dbc.Row([
        dbc.Col(dcc.Graph(id="chart-groceries-trend", className="dash-graph"), md=8),
    ]),
])


def _safe_chart(fn, *args, **kwargs):
    """Build a figure; a failing chart becomes an error figure instead of breaking the page."""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        import plotly.graph_objects as go
        return go.Figure().add_annotation(text=f"Chart error: {exc}", showarrow=False)


@callback(
    Output("kpi-cards", "children"),
    Output("chart-trend", "figure"),
    Output("chart-donut", "figure"),
    Output("chart-weekly", "figure"),
    Output("chart-merchants", "figure"),
    Output("chart-sub-breakdown", "figure"),
    Output("chart-heatmap", "figure"),
    Output("chart-groceries-trend", "figure"),
    Input("period-select", "value"),
    Input("expense-deleted-store", "data"),
    Input("dash-include-recurring", "value"),
)
def update_dashboard(period: str, _deleted, include_recurring=False):
    include = bool(include_recurring)
    start, end = _date_range(period)
    stats = charts.kpi_stats(start, end, include_recurring=include)

    _card_style = {"borderTop": "3px solid #14b8a6", "borderRadius": "8px"}
    kpi_cards = [
        dbc.Col(dbc.Card(dbc.CardBody([
            html.P("Total Spent", className="text-muted small mb-1"),
            html.H3(f"€{stats['total']:.2f}", className="mb-0"),
        ]), style=_card_style, className="kpi-card"), xs=4, md=4),
        dbc.Col(dbc.Card(dbc.CardBody([
            html.P("Transactions", className="text-muted small mb-1"),
            html.H3(str(stats["count"]), className="mb-0"),
        ]), style=_card_style, className="kpi-card"), xs=4, md=4),
        dbc.Col(dbc.Card(dbc.CardBody([
            html.P("Avg / Day", className="text-muted small mb-1"),
            html.H3(f"€{stats['avg_per_day']:.2f}", className="mb-0"),
        ]), style=_card_style, className="kpi-card"), xs=4, md=4),
    ]

    def _chart(fn):
        return _safe_chart(fn, start, end, include_recurring=include)

    return (
        kpi_cards,
        _chart(charts.fig_monthly_trend),
        _chart(charts.fig_category_donut),
        _chart(charts.fig_weekly_bar),
        _chart(charts.fig_top_merchants),
        _chart(charts.fig_sub_expense_breakdown),
        _chart(charts.fig_heatmap),
        _chart(charts.fig_weekly_groceries_trend),
    )


@callback(
    Output("budget-section", "children"),
    Input("budget-updated-store", "data"),
    Input("expense-deleted-store", "data"),
)
def update_budget_section(_budget_signal, _expense_signal):
    budgets = get_all_budgets()
    month_start, month_end = _current_month_range()
    bars = _render_budget_bars(budgets, month_start, month_end)
    return dbc.Card(dbc.CardBody([
        html.H6("Monthly Budgets", className="fw-semibold mb-3"),
        *bars,
    ]), style={"borderTop": "3px solid #14b8a6", "borderRadius": "8px"})


@callback(
    Output("budget-collapse", "is_open"),
    Output("budget-toggle-btn", "children"),
    Input("budget-toggle-btn", "n_clicks"),
    State("budget-collapse", "is_open"),
    prevent_initial_call=True,
)
def toggle_budget_collapse(_n_clicks, is_open):
    new_open = not is_open
    label = "Monthly Budgets ▼" if new_open else "Monthly Budgets ▶"
    return new_open, label


_DAY_LABEL = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")   # DD/MM/YYYY (daily bars)
_MONTH_LABEL = re.compile(r"^(\d{2})/(\d{4})$")              # MM/YYYY (monthly line)


def _parse_chart_label(raw) -> tuple[str, str, str, bool] | None:
    """Turn a trend-chart x label into (start_iso, end_iso, title, is_month), or None.

    Understands exactly the two labels charts.fig_monthly_trend produces:
    DD/MM/YYYY for one day and MM/YYYY for a whole month.
    """
    text = str(raw).strip()
    try:
        m = _DAY_LABEL.match(text)
        if m:
            day = date(int(m[3]), int(m[2]), int(m[1]))
            return day.isoformat(), day.isoformat(), _fmt(day.isoformat()), False
        m = _MONTH_LABEL.match(text)
        if m:
            month, year = int(m[1]), int(m[2])
            last_day = calendar.monthrange(year, month)[1]  # raises for month 0 or 13
            return (date(year, month, 1).isoformat(), date(year, month, last_day).isoformat(),
                    f"{calendar.month_name[month]} {year}", True)
    except ValueError:  # impossible date or month, e.g. 31/02/2026 or 13/2026
        return None
    return None


@callback(
    Output("day-drilldown", "children"),
    Input("chart-trend", "clickData"),
    Input("dash-include-recurring", "value"),
    prevent_initial_call=True,
)
def show_day_detail(click_data, include_recurring=False):
    """Breakdown for a clicked trend point: one day (daily bars) or a whole month (monthly line).

    Follows the dashboard's "Include recurring" switch so the list matches the bar clicked."""
    if not click_data:
        return dash.no_update
    raw = click_data["points"][0]["x"]
    parsed = _parse_chart_label(raw)
    if parsed is None:
        return dbc.Alert(f"No transactions found for {raw}.", color="info", dismissable=True)
    start, end, title, is_month = parsed
    include = bool(include_recurring)
    rows = fetch_expenses(start_date=start, end_date=end, include_recurring=include)
    if not rows:
        message = f"No transactions found for {title}."
        if not include and fetch_expenses(start_date=start, end_date=end):
            message += " Recurring expenses are hidden; turn on 'Include recurring expenses' to see them."
        return dbc.Alert(message, color="info", dismissable=True)
    total = sum(r["amount"] for r in rows)
    table_rows = [
        html.Tr([
            *([html.Td(_fmt(r["date"]), className="text-muted small")] if is_month else []),
            html.Td(r.get("merchant") or "—"),
            html.Td(html.Span(r["category"], className="small", style={"backgroundColor": "#14b8a6", "color": "#fff", "borderRadius": "4px", "padding": "2px 7px"})),
            html.Td(f"€{r['amount']:.2f}", className="fw-semibold text-end"),
            html.Td(r["description"], className="text-muted small"),
        ])
        for r in rows
    ]
    noun = "transaction" if len(rows) == 1 else "transactions"
    return dbc.Card(dbc.CardBody([
        html.Div([
            html.Span(f"Breakdown for {title}", className="fw-semibold"),
            html.Span(f"  {len(rows)} {noun} · €{total:.2f} total",
                      className="text-muted small ms-2"),
        ], className="mb-2"),
        dbc.Table(
            [
                html.Thead(html.Tr([
                    *([html.Th("Date")] if is_month else []),
                    html.Th("Store"), html.Th("Category"),
                    html.Th("Amount", className="text-end"), html.Th("Description"),
                ])),
                html.Tbody(table_rows),
                html.Tfoot(html.Tr([
                    html.Th("Total", colSpan=3 if is_month else 2, className="text-muted"),
                    html.Th(f"€{total:.2f}", className="text-end"),
                    html.Th(""),
                ])),
            ],
            hover=True, responsive=True, size="sm", className="mb-0",
        ),
    ]), style={"borderLeft": "3px solid #14b8a6", "borderRadius": "8px"})


@callback(
    Output("pending-del-expense-id", "data"),
    Output("confirm-del-expense-modal", "is_open"),
    Output("confirm-del-expense-body", "children"),
    Input({"type": "del-expense", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def open_del_expense_modal(n_clicks_list):
    import json
    ctx = dash.callback_context
    if not ctx.triggered:
        return dash.no_update, dash.no_update, dash.no_update
    for trigger in ctx.triggered:
        if trigger["value"]:
            expense_id = json.loads(trigger["prop_id"].split(".")[0])["index"]
            rows = fetch_expenses()
            row = next((r for r in rows if r["id"] == expense_id), None)
            label = f"{row['merchant'] or row['description']} €{row['amount']:.2f}" if row else f"expense #{expense_id}"
            body = ["Delete ", html.Strong(label), "?"]
            return expense_id, True, body
    return dash.no_update, dash.no_update, dash.no_update


MAX_UNDO = 20         # deletions kept for undo, newest last
UNDO_SECONDS = 10     # how long a deletion can be undone


def _now() -> float:
    return time.time()


def _undo_list(stored) -> list:
    """The undo list in last-deleted-store: a list of {"id", "label", "ts"}, oldest first.
    (Older app versions stored a single dict without "ts".)"""
    if not stored:
        return []
    return list(stored) if isinstance(stored, list) else [stored]


def _alive(undo: list) -> list:
    """Entries that can still be undone. One without a timestamp (old format) counts as expired."""
    now = _now()
    return [e for e in undo if now - e.get("ts", float("-inf")) < UNDO_SECONDS]


def _undo_text(undo: list) -> str:
    text = f"Deleted: {undo[-1]['label']}"
    earlier = len(undo) - 1
    return f"{text} · {earlier} earlier can still be undone" if earlier else text


@callback(
    Output("expense-deleted-store", "data"),
    Output("last-deleted-store", "data"),
    Output("undo-toast-container", "style"),
    Output("undo-toast-text", "children"),
    Output("confirm-del-expense-modal", "is_open", allow_duplicate=True),
    Output("undo-toast-timer", "disabled"),
    Input("confirm-del-expense-btn", "n_clicks"),
    State("pending-del-expense-id", "data"),
    State("last-deleted-store", "data"),
    prevent_initial_call=True,
)
def handle_delete(n_clicks, expense_id, undo_store=None):
    if not n_clicks or not expense_id:
        return (dash.no_update,) * 6
    rows = fetch_expenses()
    row = next((r for r in rows if r["id"] == expense_id), None)
    if row is None:
        # already deleted (a second click on Delete) or unknown: change nothing, just close the dialog
        return (dash.no_update,) * 4 + (False, dash.no_update)
    delete_expense(expense_id)
    label = f"{row['merchant'] or row['description']} €{row['amount']:.2f}"
    entry = {"id": expense_id, "label": label, "ts": _now()}
    undo = (_alive(_undo_list(undo_store)) + [entry])[-MAX_UNDO:]
    return (
        {"action": "delete", "id": expense_id},
        undo,
        _TOAST_VISIBLE,
        _undo_text(undo),
        False,
        False,      # the timer ticks while there is something to undo
    )


@callback(
    Output("confirm-del-expense-modal", "is_open", allow_duplicate=True),
    Input("confirm-del-expense-cancel", "n_clicks"),
    prevent_initial_call=True,
)
def cancel_del_expense(n_clicks):
    return False


@callback(
    Output("expense-deleted-store", "data", allow_duplicate=True),
    Output("last-deleted-store", "data", allow_duplicate=True),
    Output("undo-toast-container", "style", allow_duplicate=True),
    Output("undo-toast-text", "children", allow_duplicate=True),
    Output("undo-toast-timer", "disabled", allow_duplicate=True),
    Input("undo-expense-btn", "n_clicks"),
    State("last-deleted-store", "data"),
    prevent_initial_call=True,
)
def handle_restore(n_clicks, undo_store):
    """Undo restores the most recent deletion; the toast stays while earlier ones can still be undone."""
    undo = _undo_list(undo_store)
    if not n_clicks or not undo:
        return (dash.no_update,) * 5
    last, remaining = undo[-1], undo[:-1]
    restore_expense(last["id"])
    action = {"action": "restore", "id": last["id"]}
    if remaining:
        return action, remaining, _TOAST_VISIBLE, _undo_text(remaining), False
    return action, None, _TOAST_HIDDEN, dash.no_update, True


@callback(
    Output("undo-toast-container", "style", allow_duplicate=True),
    Output("last-deleted-store", "data", allow_duplicate=True),
    Output("undo-toast-text", "children", allow_duplicate=True),
    Output("undo-toast-timer", "disabled", allow_duplicate=True),
    Input("undo-toast-timer", "n_intervals"),
    State("last-deleted-store", "data"),
    prevent_initial_call=True,
)
def hide_undo_toast(n_intervals, undo_store):
    """Every second: drop the deletions older than UNDO_SECONDS, and only those. The toast goes
    away when none are left. Nothing is returned when nothing changes, so a tick never overwrites
    a store the user just updated."""
    if not n_intervals:
        return (dash.no_update,) * 4
    undo = _undo_list(undo_store)
    alive = _alive(undo)
    if not alive:
        return _TOAST_HIDDEN, None, dash.no_update, True
    if len(alive) == len(undo):
        return (dash.no_update,) * 4
    return dash.no_update, alive, _undo_text(alive), dash.no_update
