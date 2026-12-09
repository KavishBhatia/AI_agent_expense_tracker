# pages/history.py
from datetime import date, datetime, timedelta

import json
import re

import dash
import dash_bootstrap_components as dbc
from dash import ALL, callback, clientside_callback, dcc, html, Input, Output, State

from expense_tracker_agent.categoriser import ClassificationError, classify_expenses
from expense_tracker_agent.csv_io import csv_safe
from expense_tracker_agent.db import (
    OFFLINE_SOURCES,
    SOURCE_AI_RECHECKED,
    SOURCE_REVIEWED,
    count_expenses_by_source,
    fetch_expense,
    fetch_expenses,
    fetch_expenses_by_source,
    update_expense,
    update_expense_category,
    update_expense_source,
)
from expense_tracker_agent.tools import CATEGORIES

dash.register_page(__name__, path="/history", name="History")


# ── Pure stat helpers ─────────────────────────────────────────────────────────

def compute_weekly_avg(rows: list[dict], category: str) -> float:
    """Average Mon–Sun weekly spend for `category` across all complete weeks with data."""
    filtered = [r for r in rows if r["category"] == category]
    if not filtered:
        return 0.0
    today = date.today()
    current_monday = today - timedelta(days=today.weekday())
    weekly: dict[tuple, float] = {}
    for r in filtered:
        d = date.fromisoformat(r["date"])
        if d >= current_monday:  # exclude current incomplete week
            continue
        week_key = d.isocalendar()[:2]  # (year, ISO-week) — ISO weeks are Mon–Sun
        weekly[week_key] = weekly.get(week_key, 0.0) + r["amount"]
    if not weekly:
        return 0.0
    return sum(weekly.values()) / len(weekly)


def compute_monthly_avg(rows: list[dict], category: str) -> float:
    """Average 1st–last-day monthly spend for `category` across all complete months with data."""
    filtered = [r for r in rows if r["category"] == category]
    if not filtered:
        return 0.0
    today = date.today()
    current_month_start = today.replace(day=1)
    monthly: dict[tuple, float] = {}
    for r in filtered:
        d = date.fromisoformat(r["date"])
        if d >= current_month_start:  # exclude current incomplete month
            continue
        key = (d.year, d.month)
        monthly[key] = monthly.get(key, 0.0) + r["amount"]
    if not monthly:
        return 0.0
    return sum(monthly.values()) / len(monthly)


def last_purchase_info(rows: list[dict], category: str) -> dict | None:
    """Return the most recent row for `category`, or None."""
    filtered = [r for r in rows if r["category"] == category]
    if not filtered:
        return None
    return max(filtered, key=lambda r: r["date"])


# ── Layout helpers ────────────────────────────────────────────────────────────

_CAT_OPTIONS = [{"label": "All Categories", "value": ""}] + [
    {"label": c, "value": c} for c in CATEGORIES
]

_CARD_STYLE = {"borderTop": "3px solid #14b8a6", "borderRadius": "8px"}


def _stat_card(label: str, value: str, sub: str = "", xs: int = 12):
    """A phone shows `xs` of 12 columns (the two averages side by side, the long last-purchase text
    on its own row); a laptop shows three across."""
    body_children = [
        html.P(label, className="text-muted small mb-1"),
        html.H4(value, className="mb-0"),
    ]
    if sub:
        body_children.append(html.Small(sub, className="text-muted"))
    return dbc.Col(dbc.Card(dbc.CardBody(body_children), style=_CARD_STYLE, className="kpi-card"), xs=xs, md=4)


def _fmt(iso: str) -> str:
    try:
        y, m, d = iso.split("-")
        return f"{d}/{m}/{y}"
    except Exception:
        return iso


def _days_ago(iso: str) -> str:
    try:
        delta = (date.today() - date.fromisoformat(iso)).days
        if delta == 0:
            return "today"
        if delta == 1:
            return "yesterday"
        return f"{delta} days ago"
    except Exception:
        return ""


_KIND_OPTIONS = [
    {"label": "All expenses", "value": "all"},
    {"label": "Only recurring", "value": "recurring"},
    {"label": "Hide recurring", "value": "one-off"},
]


def filter_rows(rows: list[dict], category, keyword, kind: str = "all") -> list[dict]:
    """Rows matching the category, keyword and kind filters, newest first.

    kind: "all", "recurring" (only expenses a recurring item generated) or "one-off"
    (everything else). Anything unknown is treated as "all".
    """
    kw = (keyword or "").strip().lower()
    matching = []
    for r in rows:
        if category and r["category"] != category:
            continue
        if kw and not (kw in (r.get("merchant") or "").lower()
                       or kw in r.get("description", "").lower()):
            continue
        is_recurring = r.get("source") == "recurring"
        if (kind == "recurring" and not is_recurring) or (kind == "one-off" and is_recurring):
            continue
        matching.append(r)
    matching.sort(key=lambda r: r["date"], reverse=True)
    return matching


layout = html.Div([
    dcc.Store(id="history-cat-updated-store"),
    dcc.Store(id="history-expense-updated-store"),
    dcc.Store(id="history-page-num", data=1),
    dcc.Store(id="editing-expense-id"),
    dcc.Store(id="history-recheck-store"),
    html.H5("History", className="mb-1"),
    html.P("Browse past transactions and track spending by category.",
           className="text-muted mb-4"),

    dbc.Modal([
        dbc.ModalHeader(dbc.ModalTitle("Edit Expense")),
        dbc.ModalBody([
            dbc.Row([
                dbc.Col([
                    dbc.Label("Amount (€)", className="small"),
                    dbc.Input(id="edit-e-amount", type="number", min=0, step=0.01),
                ], md=3),
                dbc.Col([
                    dbc.Label("Merchant", className="small"),
                    dbc.Input(id="edit-e-merchant", type="text", placeholder="Optional"),
                ], md=4),
                dbc.Col([
                    dbc.Label("Category", className="small"),
                    dbc.Select(id="edit-e-category",
                               options=[{"label": c, "value": c} for c in CATEGORIES]),
                ], md=5),
            ], className="mb-2 g-2"),
            dbc.Row([
                dbc.Col([
                    dbc.Label("Description", className="small"),
                    dbc.Input(id="edit-e-description", type="text"),
                ], md=8),
                dbc.Col([
                    dbc.Label("Date", className="small"),
                    dcc.DatePickerSingle(id="edit-e-date",
                                         display_format="DD MMM YYYY",
                                         style={"width": "100%"}),
                ], md=4),
            ], className="g-2"),
            html.Div(id="edit-e-feedback", className="mt-2"),
        ]),
        dbc.ModalFooter([
            dbc.Button("Cancel", id="edit-e-cancel", color="secondary", n_clicks=0),
            dbc.Button("Save", id="edit-e-save", n_clicks=0,
                       style={"backgroundColor": "#0d9488", "borderColor": "#0d9488",
                              "color": "#fff"}),
        ]),
    ], id="edit-expense-modal", is_open=False, size="lg"),

    # ── Expenses saved while Gemini was unavailable ────────────────────────
    dbc.Alert([
        html.Span(id="offline-recheck-text"),
        dbc.Button("Re-check with Gemini", id="recheck-offline-btn", color="warning",
                   size="sm", className="ms-3", n_clicks=0),
    ], id="offline-recheck-alert", is_open=False, color="warning", className="mb-3"),
    html.Div(id="offline-recheck-feedback"),

    # ── Category insights ──────────────────────────────────────────────────
    dbc.Card(dbc.CardBody([
        html.H6("Category Insights", className="fw-semibold mb-3"),
        html.Div(id="history-stat-cards"),
    ]), className="mb-4"),

    # ── Transaction browser ────────────────────────────────────────────────
    dbc.Card(dbc.CardBody([
        html.H6("Transactions", className="fw-semibold mb-3"),
        dcc.Download(id="history-download-csv"),
        dbc.Row([
            dbc.Col([
                html.Label("Category", className="small text-muted mb-1"),
                dbc.Select(id="history-filter-cat", options=_CAT_OPTIONS, value="Groceries"),
            ], xs=5, md=3),
            dbc.Col([
                html.Label("Show", htmlFor="history-filter-kind", className="small text-muted mb-1"),
                dbc.Select(id="history-filter-kind", options=_KIND_OPTIONS, value="all"),
            ], xs=5, md=3),
            # Phones: the search box hides behind this icon (it is always visible on a laptop)
            dbc.Col(
                html.Button(
                    [html.Span("🔍", **{"aria-hidden": "true"}), html.Span("Search", className="visually-hidden")],
                    id="history-search-toggle", n_clicks=0, type="button",
                    title="Search", className="btn btn-outline-secondary w-100",
                    **{"aria-controls": "history-search-col", "aria-expanded": "false"},
                ),
                xs=2, className="d-md-none d-flex align-items-end",
            ),
            dbc.Col([
                html.Label("Search", className="small text-muted mb-1"),
                dbc.Input(
                    id="history-search",
                    placeholder='e.g. "protein", "dm", "Rewe"',
                    type="text",
                    debounce=False,
                ),
            ], id="history-search-col", xs=12, md=6, className="d-none d-md-block mt-2 mt-md-0"),
        ], className="mb-3"),
        dbc.Row([
            dbc.Col(html.Div(id="history-results-count", className="text-muted small")),
            dbc.Col(
                dbc.Button("⬇ Export CSV", id="history-export-btn",
                           color="outline-secondary", size="sm"),
                width="auto",
            ),
        ], className="mb-2 align-items-center"),
        html.Div(id="history-table"),
        dbc.Row([
            dbc.Col(
                dbc.Button("← Prev", id="history-prev-btn", color="outline-secondary",
                           size="sm", disabled=True),
                width="auto",
            ),
            dbc.Col(
                html.Span(id="history-page-info", className="text-muted small"),
                width="auto", className="d-flex align-items-center",
            ),
            dbc.Col(
                dbc.Button("Next →", id="history-next-btn", color="outline-secondary",
                           size="sm", disabled=True),
                width="auto",
            ),
        ], className="mt-3 justify-content-center g-2", align="center"),
    ])),
])


# ── Callbacks ─────────────────────────────────────────────────────────────────


# Phones: the magnifier opens and closes the search box. Runs in the browser, so typing does not
# make a server round trip. The box stays open while a search term is set, so you can always see
# and clear what is filtering the list, and the icon is highlighted then. Opening puts the cursor
# in the field.
SEARCH_JS = """
function(nClicks, value) {
    var open = ((nClicks || 0) % 2) === 1;
    var active = !!(value && String(value).trim());
    var shown = open || active;
    var trigger = window.dash_clientside.callback_context.triggered_id;
    if (shown && trigger === 'history-search-toggle') {
        setTimeout(function () {
            var box = document.getElementById('history-search');
            if (box) { box.focus(); }
        }, 50);
    }
    return [
        shown ? 'mt-2 mt-md-0' : 'd-none d-md-block mt-2 mt-md-0',
        active ? 'btn btn-primary w-100' : 'btn btn-outline-secondary w-100',
        shown ? 'true' : 'false'
    ];
}
"""

clientside_callback(
    SEARCH_JS,
    Output("history-search-col", "className"),
    Output("history-search-toggle", "className"),
    Output("history-search-toggle", "aria-expanded"),
    Input("history-search-toggle", "n_clicks"),
    Input("history-search", "value"),
)


@callback(
    Output("history-stat-cards", "children"),
    Input("history-filter-cat", "value"),
    Input("expense-deleted-store", "data"),
    Input("history-cat-updated-store", "data"),
    Input("history-expense-updated-store", "data"),
)
def update_stat_cards(category: str, _deleted, _cat_updated, _expense_updated):
    """Update the three stat cards when the transaction browser category changes."""
    if not category:
        return html.P("Select a specific category below (not \"All Categories\") to see averages.", className="text-muted small")
    rows = fetch_expenses()
    avg_week = compute_weekly_avg(rows, category)
    avg_month = compute_monthly_avg(rows, category)
    last = last_purchase_info(rows, category)
    if last:
        last_text = f"{_fmt(last['date'])} · {last.get('merchant') or '—'}"
        last_sub = f"€{last['amount']:.2f} · {_days_ago(last['date'])}"
    else:
        last_text = "No purchases yet"
        last_sub = ""
    return dbc.Row([
        _stat_card("Avg / Week", f"€{avg_week:.2f}", "Mon–Sun, all time", xs=6),
        _stat_card("Avg / Month", f"€{avg_month:.2f}", "1st–last day, all time", xs=6),
        _stat_card("Last Purchase", last_text, last_sub, xs=12),
    ], className="gy-2")


_PAGE_SIZE = 10


def _parse_page_info(page_info: str | None) -> tuple[int, int]:
    """Return current page and total pages parsed from 'Page X of Y' text."""
    match = re.search(r"Page\s+(\d+)\s+of\s+(\d+)", page_info or "")
    if not match:
        return 1, 1
    return int(match.group(1)), int(match.group(2))


@callback(
    Output("history-results-count", "children"),
    Output("history-table", "children"),
    Output("history-page-info", "children"),
    Output("history-prev-btn", "disabled"),
    Output("history-next-btn", "disabled"),
    Input("history-filter-cat", "value"),
    Input("history-search", "value"),
    Input("expense-deleted-store", "data"),
    Input("history-cat-updated-store", "data"),
    Input("history-expense-updated-store", "data"),
    Input("history-page-num", "data"),
    Input("history-filter-kind", "value"),
)
def update_table(category: str, keyword: str, _deleted, _cat_updated, _expense_updated, page_num,
                 kind: str = "all"):
    """Filter and render the transaction table with pagination."""
    filtered = filter_rows(fetch_expenses(), category, keyword, kind)

    total = len(filtered)
    total_pages = max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE)
    page = max(1, min(page_num or 1, total_pages))
    page_rows = filtered[(page - 1) * _PAGE_SIZE : page * _PAGE_SIZE]

    if not page_rows:
        return (
            "0 transactions found",
            html.P("No transactions match your search.", className="text-muted small mt-2"),
            "",
            True,
            True,
        )

    count_text = f"{total} transaction{'s' if total != 1 else ''} found"
    page_info = f"Page {page} of {total_pages}"
    table = dbc.Table(
        [
            html.Thead(html.Tr([
                html.Th("Date"), html.Th("Store"), html.Th("Category"),
                html.Th("Amount", className="text-end"), html.Th("Description"), html.Th(),
            ])),
            html.Tbody([
                html.Tr([
                    html.Td(_fmt(r["date"]), className="text-muted small hist-date"),
                    html.Td(r.get("merchant") or "—", className="hist-store"),
                    html.Td(
                        dbc.Select(
                            id={"type": "hist-cat-select", "index": r["id"]},
                            options=[{"label": c, "value": c} for c in CATEGORIES],
                            value=r["category"],
                            size="sm",
                            style={"fontSize": "12px", "minWidth": "150px"},
                        ),
                        className="hist-cat",
                    ),
                    html.Td(f"€{r['amount']:.2f}", className="fw-semibold text-end hist-amount"),
                    html.Td([
                        r["description"],
                        *([dbc.Badge("recurring", color="info", className="ms-2")]
                          if r.get("source") == "recurring" else []),
                    ], className="text-muted small hist-desc"),
                    html.Td([
                        dbc.Button("✎", id={"type": "edit-expense", "index": r["id"]},
                                   size="sm", color="link", title="Edit expense",
                                   style={"color": "#6c757d", "padding": "0 4px", "lineHeight": "1"}),
                        dbc.Button("×", id={"type": "del-expense", "index": r["id"]},
                                   size="sm", color="link", title="Delete expense",
                                   style={"color": "#dc3545", "padding": "0 4px", "lineHeight": "1"}),
                    ], className="text-center text-nowrap hist-actions"),
                ])
                for r in page_rows
            ]),
        ],
        hover=True, responsive=True, size="sm", className="mb-0 hist-table",
    )
    return count_text, table, page_info, page <= 1, page >= total_pages


@callback(
    Output("history-page-num", "data"),
    Input("history-prev-btn", "n_clicks"),
    State("history-page-info", "children"),
    prevent_initial_call=True,
)
def go_prev(n_clicks, page_info):
    page, _ = _parse_page_info(page_info)
    return max(1, page - 1)


@callback(
    Output("history-page-num", "data", allow_duplicate=True),
    Input("history-next-btn", "n_clicks"),
    State("history-page-info", "children"),
    prevent_initial_call=True,
)
def go_next(n_clicks, page_info):
    page, total_pages = _parse_page_info(page_info)
    return min(total_pages, page + 1)


@callback(
    Output("history-page-num", "data", allow_duplicate=True),
    Input("history-filter-cat", "value"),
    Input("history-search", "value"),
    Input("history-filter-kind", "value"),
    prevent_initial_call=True,
)
def reset_page_on_filter_change(_cat, _kw, _kind=None):
    return 1


def _mark_reviewed(expense_id: int) -> None:
    """The user edited an expense that was saved without Gemini: keep their edit on re-check."""
    row = fetch_expense(expense_id)
    if row and row.get("source") in OFFLINE_SOURCES:
        update_expense_source(expense_id, SOURCE_REVIEWED)


@callback(
    Output("offline-recheck-alert", "is_open"),
    Output("offline-recheck-text", "children"),
    Input("expense-deleted-store", "data"),
    Input("history-cat-updated-store", "data"),
    Input("history-expense-updated-store", "data"),
    Input("history-recheck-store", "data"),
)
def update_recheck_notice(_deleted, _cat_updated, _expense_updated, _rechecked):
    """Show how many expenses were saved without Gemini and still await a re-check."""
    count = count_expenses_by_source(OFFLINE_SOURCES)
    if not count:
        return False, ""
    noun = "expense was" if count == 1 else "expenses were"
    return True, f"{count} {noun} saved without Gemini; their category may be a guess."


@callback(
    Output("offline-recheck-feedback", "children"),
    Output("history-recheck-store", "data"),
    Input("recheck-offline-btn", "n_clicks"),
    prevent_initial_call=True,
)
def recheck_offline_expenses(n_clicks):
    """Re-categorise only the offline-saved expenses with Gemini; never overwrite on failure."""
    if not n_clicks:
        return dash.no_update, dash.no_update
    rows = fetch_expenses_by_source(OFFLINE_SOURCES)
    if not rows:
        return dbc.Alert("Nothing to re-check.", color="info", duration=4000, dismissable=True), \
            dash.no_update
    items = [{"description": r.get("description") or "", "merchant": r.get("merchant") or ""}
             for r in rows]
    try:
        categories = classify_expenses(items, strict=True, use_rules=False)
    except ClassificationError:
        return (
            dbc.Alert("Could not re-check with Gemini (it is unavailable or returned unusable "
                      "categories). Nothing was changed.",
                      color="warning", dismissable=True),
            dash.no_update,
        )
    for row, category in zip(rows, categories):
        update_expense_category(row["id"], category)
        update_expense_source(row["id"], SOURCE_AI_RECHECKED)
    noun = "expense" if len(rows) == 1 else "expenses"
    return (
        dbc.Alert(f"Re-checked {len(rows)} {noun} with Gemini.", color="success",
                  duration=4000, dismissable=True),
        {"rechecked_at": datetime.now().isoformat(timespec="seconds")},
    )


@callback(
    Output("history-cat-updated-store", "data"),
    Input({"type": "hist-cat-select", "index": ALL}, "value"),
    prevent_initial_call=True,
)
def update_category_inline(values):
    """Persist an inline category change to the database."""
    ctx = dash.callback_context
    for trigger in ctx.triggered:
        if trigger["value"]:
            expense_id = json.loads(trigger["prop_id"].split(".")[0])["index"]
            update_expense_category(expense_id, trigger["value"])
            _mark_reviewed(expense_id)
    return ctx.triggered_id


@callback(
    Output("editing-expense-id", "data"),
    Output("edit-expense-modal", "is_open"),
    Output("edit-e-amount", "value"),
    Output("edit-e-merchant", "value"),
    Output("edit-e-category", "value"),
    Output("edit-e-description", "value"),
    Output("edit-e-date", "date"),
    Input({"type": "edit-expense", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def open_edit_expense_modal(n_clicks_list):
    """Pre-fill and open the edit modal for the clicked row."""
    ctx = dash.callback_context
    if not ctx.triggered:
        return (dash.no_update,) * 7
    for trigger in ctx.triggered:
        if trigger["value"]:
            expense_id = json.loads(trigger["prop_id"].split(".")[0])["index"]
            expense = fetch_expense(expense_id)
            if not expense:
                return (dash.no_update,) * 7
            return (
                expense_id,
                True,
                expense["amount"],
                expense["merchant"],
                expense["category"],
                expense["description"],
                expense["date"],
            )
    return (dash.no_update,) * 7


@callback(
    Output("edit-expense-modal", "is_open", allow_duplicate=True),
    Output("history-expense-updated-store", "data"),
    Output("edit-e-feedback", "children"),
    Input("edit-e-save", "n_clicks"),
    Input("edit-e-cancel", "n_clicks"),
    State("editing-expense-id", "data"),
    State("edit-e-amount", "value"),
    State("edit-e-merchant", "value"),
    State("edit-e-category", "value"),
    State("edit-e-description", "value"),
    State("edit-e-date", "date"),
    prevent_initial_call=True,
)
def save_edit_expense(save_clicks, cancel_clicks, expense_id,
                      amount, merchant, category, description, date_val):
    """Validate and persist an edited expense."""
    ctx = dash.callback_context
    if ctx.triggered_id == "edit-e-cancel":
        return False, dash.no_update, ""
    if not save_clicks or not expense_id:
        return dash.no_update, dash.no_update, dash.no_update
    if not amount or float(amount) <= 0:
        return (
            True, dash.no_update,
            dbc.Alert("Amount must be greater than 0.", color="danger", className="py-1 small"),
        )
    if not category:
        return (
            True, dash.no_update,
            dbc.Alert("Category is required.", color="danger", className="py-1 small"),
        )
    if not description or not description.strip():
        return (
            True, dash.no_update,
            dbc.Alert("Description is required.", color="danger", className="py-1 small"),
        )
    if not date_val:
        return (
            True, dash.no_update,
            dbc.Alert("Date is required.", color="danger", className="py-1 small"),
        )
    update_expense(
        expense_id,
        float(amount),
        merchant or None,
        category,
        description.strip(),
        date_val[:10],
    )
    _mark_reviewed(expense_id)
    return False, expense_id, ""


@callback(
    Output("history-download-csv", "data"),
    Input("history-export-btn", "n_clicks"),
    State("history-filter-cat", "value"),
    State("history-search", "value"),
    State("history-filter-kind", "value"),
    prevent_initial_call=True,
)
def export_csv(n_clicks, category, keyword, kind="all"):
    """Download all rows matching the current filters as a CSV file."""
    import csv
    import io

    filtered = filter_rows(fetch_expenses(), category, keyword, kind)

    buf = io.StringIO(newline="")
    fields = ["date", "merchant", "category", "amount", "description"]
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    text_fields = ("merchant", "category", "description")
    writer.writerows(
        {**row, **{f: csv_safe(row.get(f)) for f in text_fields}} for row in filtered
    )

    filename = f"expenses_{category or 'all'}_{date.today().isoformat()}.csv"
    # BOM: German Excel then reads the UTF-8 file with umlauts and the euro sign intact
    return dcc.send_string("\ufeff" + buf.getvalue(), filename)
