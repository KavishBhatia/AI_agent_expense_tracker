# pages/recurring.py
import json
import threading
from datetime import date, datetime

import dash
import dash_bootstrap_components as dbc
from dash import ALL, Input, Output, State, callback, dcc, html

from expense_tracker_agent import recurring as rec
from expense_tracker_agent.db import delete_recurring, fetch_recurring, fetch_recurring_item, normalize_merchant
from expense_tracker_agent.double_submit import is_recent
from expense_tracker_agent.tools import CATEGORIES

dash.register_page(__name__, path="/recurring", name="Recurring")

_DEFAULT_CATEGORY = "Housing & Utilities"
_FREQUENCY_OPTIONS = [
    {"label": "Weekly", "value": "weekly"},
    {"label": "Monthly", "value": "monthly"},
    {"label": "Yearly", "value": "yearly"},
]
_CARD_STYLE = {"borderTop": "3px solid #14b8a6", "borderRadius": "8px"}


def _fmt(iso: str) -> str:
    """YYYY-MM-DD -> DD/MM/YYYY for display."""
    try:
        y, m, d = iso.split("-")
        return f"{d}/{m}/{y}"
    except ValueError:
        return iso


def _stamp(key: str) -> dict:
    """A changing value, so writing it to a store always triggers its listeners."""
    return {key: datetime.now().isoformat(timespec="seconds")}


# ── Rendering ─────────────────────────────────────────────────────────────────

def _stat_card(label: str, value: str, sub: str = ""):
    return dbc.Col(dbc.Card(dbc.CardBody([
        html.Div(label, className="small text-muted"),
        html.Div(value, className="fs-4 fw-semibold"),
        html.Div(sub, className="small text-muted"),
    ]), style=_CARD_STYLE), md=4, className="mb-3")


def render_summary(today: date | None = None):
    """Normalised monthly cost of everything recurring, next to this month's real spending."""
    s = rec.summary(today)
    breakdown = "  ·  ".join(
        f"{category} €{amount:.2f}"
        for category, amount in sorted(s["by_category"].items(), key=lambda kv: -kv[1])
    )
    return html.Div([
        dbc.Row([
            _stat_card("Recurring per month (normalised)", f"€{s['monthly_total']:.2f}",
                       f"{s['active_count']} active · weekly x 52/12, yearly / 12"),
            _stat_card("Spent this month so far", f"€{s['spent_this_month']:.2f}",
                       "all expenses, recurring and one-off"),
            _stat_card("of which recurring", f"€{s['recurring_this_month']:.2f}",
                       "already added this month"),
        ]),
        html.Div(breakdown, className="small text-muted mb-3") if breakdown else html.Div(),
    ])


def _status_badge(status: str):
    color = {"Active": "success", "Paused": "warning", "Ended": "secondary"}[status]
    return dbc.Badge(status, color=color)


def _row(item: dict):
    status = rec.status(item)
    monthly = rec.monthly_equivalent(item["amount"], item["frequency"])
    toggle_label = "Resume" if status == "Paused" else "Pause"
    return html.Tr([
        html.Td([
            html.Div(item["description"], className="fw-semibold"),
            html.Small(item["merchant"] or "", className="text-muted"),
        ], className="rec-desc"),
        html.Td(item["category"], className="small rec-cat"),
        html.Td(item["frequency"].capitalize(), className="rec-freq"),
        html.Td(f"€{item['amount']:.2f}", className="text-end rec-amount"),
        html.Td(f"€{monthly:.2f}", className="text-end text-muted rec-monthly"),
        html.Td(_fmt(item["next_due"]) if status == "Active" else "—", className="rec-next"),
        html.Td(_status_badge(status), className="rec-status"),
        html.Td([
            dbc.Button("Edit", id={"type": "rec-edit", "index": item["id"]}, size="sm",
                       color="outline-secondary", className="me-1", n_clicks=0),
            dbc.Button(toggle_label, id={"type": "rec-toggle", "index": item["id"]}, size="sm",
                       color="outline-warning", className="me-1", n_clicks=0,
                       disabled=(status == "Ended")),
            dbc.Button("✕", id={"type": "rec-delete", "index": item["id"]}, size="sm",
                       color="outline-danger", n_clicks=0),
        ], className="text-nowrap rec-actions"),
    ])


def render_table():
    items = fetch_recurring()
    if not items:
        return html.P(
            "No recurring expenses yet. Add rent, subscriptions or other fixed costs with "
            "'+ Add recurring'.", className="text-muted")
    return dbc.Table([
        html.Thead(html.Tr([
            html.Th("Description"), html.Th("Category"), html.Th("Repeats"),
            html.Th("Amount", className="text-end"), html.Th("Per month", className="text-end"),
            html.Th("Next due"), html.Th("Status"), html.Th(""),
        ])),
        html.Tbody([_row(i) for i in items]),
    ], hover=True, responsive=True, size="sm", className="align-middle rec-table")


def layout():
    return html.Div([
        dcc.Store(id="recurring-editing-id"),
        dcc.Store(id="recurring-pending-delete-id"),
        dcc.Store(id="recurring-refresh"),
        dbc.Row([
            dbc.Col(html.H4("Recurring expenses", className="mb-0"), width="auto"),
            dbc.Col(
                dbc.Button("+ Add recurring", id="recurring-add-btn", size="sm", n_clicks=0,
                           style={"backgroundColor": "#14b8a6", "borderColor": "#14b8a6",
                                  "color": "#fff"}),
                width="auto", className="ms-auto"),
        ], align="center", className="mb-2"),
        html.P("Fixed costs are added automatically when they fall due. Past start dates are "
               "not back-filled.", className="text-muted small mb-4"),
        html.Div(render_summary(), id="recurring-summary"),
        html.Div(render_table(), id="recurring-table"),

        dbc.Modal([
            dbc.ModalHeader(dbc.ModalTitle("Recurring expense")),
            dbc.ModalBody([
                dbc.Row([
                    dbc.Col([dbc.Label("Amount (€)"),
                             dbc.Input(id="rec-amount", type="number", min=0, step=0.01)], md=4),
                    dbc.Col([dbc.Label("Repeats"),
                             dbc.Select(id="rec-frequency", options=_FREQUENCY_OPTIONS,
                                        value="monthly")], md=4),
                    dbc.Col([dbc.Label("Category"),
                             dbc.Select(id="rec-category",
                                        options=[{"label": c, "value": c} for c in CATEGORIES],
                                        value=_DEFAULT_CATEGORY)], md=4),
                ], className="mb-3"),
                dbc.Row([
                    dbc.Col([dbc.Label("Description"),
                             dbc.Input(id="rec-description", type="text",
                                       placeholder='e.g. "Rent"')], md=7),
                    dbc.Col([dbc.Label("Merchant"),
                             dbc.Input(id="rec-merchant", type="text",
                                       placeholder="Optional")], md=5),
                ], className="mb-3"),
                dbc.Row([
                    dbc.Col([dbc.Label("Starts"),
                             html.Div(dcc.DatePickerSingle(
                                 id="rec-start", display_format="DD MMM YYYY",
                                 date=date.today().isoformat()))], md=6),
                    dbc.Col([dbc.Label("Ends (optional)"),
                             html.Div(dcc.DatePickerSingle(
                                 id="rec-end", display_format="DD MMM YYYY",
                                 placeholder="No end date", clearable=True))], md=6),
                ]),
                html.Div(id="rec-feedback", className="mt-3"),
            ]),
            dbc.ModalFooter([
                dbc.Button("Cancel", id="rec-cancel", color="secondary", n_clicks=0),
                dbc.Button("Save", id="rec-save", n_clicks=0,
                           style={"backgroundColor": "#14b8a6", "borderColor": "#14b8a6",
                                  "color": "#fff"}),
            ]),
        ], id="recurring-modal", is_open=False, size="lg"),

        dbc.Modal([
            dbc.ModalHeader(dbc.ModalTitle("Delete recurring expense?")),
            dbc.ModalBody(html.Div(id="recurring-delete-body")),
            dbc.ModalFooter([
                dbc.Button("Cancel", id="recurring-delete-cancel", color="secondary", n_clicks=0),
                dbc.Button("Delete", id="recurring-delete-confirm", color="danger", n_clicks=0),
            ]),
        ], id="recurring-delete-modal", is_open=False),
    ])


# ── Callbacks ─────────────────────────────────────────────────────────────────

def _clicked_item_id(ctx) -> int | None:
    """Index of the pattern-matching button that was actually clicked, if any."""
    for trigger in ctx.triggered:
        if trigger["value"]:
            return json.loads(trigger["prop_id"].split(".")[0])["index"]
    return None


@callback(
    Output("recurring-modal", "is_open"),
    Output("recurring-editing-id", "data"),
    Output("rec-amount", "value"),
    Output("rec-description", "value"),
    Output("rec-merchant", "value"),
    Output("rec-category", "value"),
    Output("rec-frequency", "value"),
    Output("rec-start", "date"),
    Output("rec-end", "date"),
    Output("rec-feedback", "children"),
    Input("recurring-add-btn", "n_clicks"),
    Input({"type": "rec-edit", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def open_recurring_modal(add_clicks, edit_clicks_list):
    ctx = dash.callback_context
    nothing = (dash.no_update,) * 10
    if not ctx.triggered:
        return nothing
    if ctx.triggered_id == "recurring-add-btn":
        return (True, None, None, "", "", _DEFAULT_CATEGORY, "monthly",
                date.today().isoformat(), None, "")
    rid = _clicked_item_id(ctx)
    item = fetch_recurring_item(rid) if rid is not None else None
    if item is None:
        return nothing
    return (True, rid, item["amount"], item["description"], item["merchant"] or "",
            item["category"], item["frequency"], item["start_date"], item["end_date"], "")


DOUBLE_CLICK_SECONDS = 5      # an identical new item saved this recently is a double click
_SAVE_LOCK = threading.Lock()


def _just_created(amount, description, merchant, category, frequency, start, end) -> bool:
    """Was an item with exactly these values created a moment ago (a double click on Save)?"""
    try:
        wanted = (float(amount), (description or "").strip(), normalize_merchant((merchant or "").strip() or None),
                  category, frequency, str(start)[:10], (str(end)[:10] if end else None))
    except (TypeError, ValueError):
        return False
    for item in fetch_recurring():
        if is_recent(item["created_at"], DOUBLE_CLICK_SECONDS) and wanted == (
                item["amount"], item["description"], item["merchant"], item["category"],
                item["frequency"], item["start_date"], item["end_date"]):
            return True
    return False


@callback(
    Output("recurring-modal", "is_open", allow_duplicate=True),
    Output("rec-feedback", "children", allow_duplicate=True),
    Output("recurring-refresh", "data"),
    Output("expense-deleted-store", "data", allow_duplicate=True),
    Input("rec-save", "n_clicks"),
    Input("rec-cancel", "n_clicks"),
    State("recurring-editing-id", "data"),
    State("rec-amount", "value"),
    State("rec-description", "value"),
    State("rec-merchant", "value"),
    State("rec-category", "value"),
    State("rec-frequency", "value"),
    State("rec-start", "date"),
    State("rec-end", "date"),
    prevent_initial_call=True,
)
def save_recurring(save_clicks, cancel_clicks, editing_id, amount, description, merchant,
                   category, frequency, start, end):
    ctx = dash.callback_context
    if ctx.triggered_id == "rec-cancel":
        return False, "", dash.no_update, dash.no_update
    if not save_clicks:
        return (dash.no_update,) * 4
    try:
        if editing_id is None:
            with _SAVE_LOCK:      # a double click must not create the item twice
                if _just_created(amount, description, merchant, category, frequency, start, end):
                    return (False,
                            dbc.Alert("Already saved a moment ago.", color="info", dismissable=True,
                                      className="py-1 small"),
                            dash.no_update, dash.no_update)
                rec.create_recurring(amount, category, description, merchant, frequency, start, end)
        else:
            rec.update_recurring_item(editing_id, amount, category, description, merchant,
                                      frequency, start, end)
    except ValueError as exc:
        return (True, dbc.Alert(str(exc), color="danger", className="py-1 small"),
                dash.no_update, dash.no_update)
    return False, "", _stamp("saved_at"), _stamp("recurring_changed")


@callback(
    Output("recurring-refresh", "data", allow_duplicate=True),
    Output("expense-deleted-store", "data", allow_duplicate=True),
    Input({"type": "rec-toggle", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def toggle_recurring(n_clicks_list):
    """Pause an active item or resume a paused one (resuming never back-fills)."""
    rid = _clicked_item_id(dash.callback_context)
    item = fetch_recurring_item(rid) if rid is not None else None
    if item is None:
        return dash.no_update, dash.no_update
    status = rec.status(item)
    if status == "Ended":
        return dash.no_update, dash.no_update
    if status == "Active":
        rec.pause_recurring(rid)
    else:
        rec.resume_recurring(rid)
    return _stamp("toggled_at"), _stamp("recurring_changed")


@callback(
    Output("recurring-delete-modal", "is_open"),
    Output("recurring-delete-body", "children"),
    Output("recurring-pending-delete-id", "data"),
    Input({"type": "rec-delete", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def open_recurring_delete_modal(n_clicks_list):
    rid = _clicked_item_id(dash.callback_context)
    item = fetch_recurring_item(rid) if rid is not None else None
    if item is None:
        return (dash.no_update,) * 3
    body = ["Delete ", html.Strong(item["description"]),
            "? Expenses it already added stay in your history; no new ones will be added."]
    return True, body, rid


@callback(
    Output("recurring-delete-modal", "is_open", allow_duplicate=True),
    Output("recurring-refresh", "data", allow_duplicate=True),
    Output("expense-deleted-store", "data", allow_duplicate=True),
    Input("recurring-delete-confirm", "n_clicks"),
    Input("recurring-delete-cancel", "n_clicks"),
    State("recurring-pending-delete-id", "data"),
    prevent_initial_call=True,
)
def confirm_delete_recurring(confirm_clicks, cancel_clicks, pending_id):
    ctx = dash.callback_context
    if ctx.triggered_id == "recurring-delete-confirm" and confirm_clicks and pending_id:
        delete_recurring(pending_id)
        return False, _stamp("deleted_at"), _stamp("recurring_changed")
    return False, dash.no_update, dash.no_update


@callback(
    Output("recurring-summary", "children"),
    Output("recurring-table", "children"),
    Input("recurring-refresh", "data"),
    prevent_initial_call=True,
)
def refresh_view(_refresh):
    return render_summary(), render_table()
