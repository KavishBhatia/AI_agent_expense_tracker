# pages/scan_receipt.py
import base64
import threading
from collections import Counter
from datetime import date as _date

import dash
import dash_bootstrap_components as dbc
from dash import Input, Output, State, callback, dash_table, dcc, html

from expense_tracker_agent.db import fetch_expenses, insert_expense, insert_expense_item, normalize_merchant
from expense_tracker_agent.double_submit import is_recent
from expense_tracker_agent.receipt_scanner import ReceiptScanError, date_needs_attention, parse_receipt
from expense_tracker_agent.tools import CATEGORIES

dash.register_page(__name__, path="/scan", name="Scan Receipt")

layout = html.Div([
    html.H5("Scan a Receipt", className="mb-3"),
    html.P(
        "Upload a photo of your receipt. AI will extract the items automatically.",
        className="text-muted mb-4",
    ),
    # Loading wraps the upload + parse-trigger so spinner shows during AI call
    dcc.Loading(
        [
            dcc.Upload(
                id="receipt-upload",
                children=html.Div(["Drag & drop or ", html.A("browse"), " (JPG / PNG)"]),
                style={
                    "width": "100%", "height": "80px", "lineHeight": "80px",
                    "borderWidth": "1px", "borderStyle": "dashed",
                    "borderRadius": "8px", "textAlign": "center", "color": "#6c757d",
                },
                accept="image/*",
            ),
            html.Div(id="receipt-parse-trigger", style={"display": "none"}),
        ],
        type="circle",
        color="#0f766e",
    ),
    dcc.Store(id="receipt-parsed-store"),   # original parsed data
    dcc.Store(id="receipt-edit-store"),     # tracks user edits to the form
    # Dynamic review form (table + editable fields rendered here)
    html.Div(id="receipt-review-section", className="mt-4"),
    # Static action buttons — shown/hidden via show_actions callback
    html.Div(
        id="receipt-actions",
        className="mt-3 gap-2",          # no d-flex here: it is !important and would beat the inline display
        style={"display": "none"},
        children=[
            dbc.Button("Confirm & Save", id="receipt-confirm-btn", color="primary", n_clicks=0),
            dbc.Button("Cancel", id="receipt-cancel-btn", color="secondary", outline=True, n_clicks=0),
        ],
    ),
    # Pop-up asking the user to check the date before anything is written to the DB
    dbc.Modal(
        [
            dbc.ModalHeader(dbc.ModalTitle("Check the receipt date")),
            dbc.ModalBody(id="receipt-date-modal-body"),
            dbc.ModalFooter([
                dbc.Button("Edit date", id="receipt-date-edit-btn", color="secondary", outline=True, n_clicks=0),
                dbc.Button("Date is correct — save", id="receipt-date-confirm-btn", color="primary", n_clicks=0),
            ]),
        ],
        id="receipt-date-modal",
        is_open=False,
        centered=True,
    ),
    html.Div(id="receipt-save-result", className="mt-3"),
    html.Hr(className="mt-4"),
    html.H6("Recently saved receipts", className="mb-2 text-muted"),
    html.Div(id="receipt-recent-list"),
])


@callback(
    Output("receipt-parsed-store", "data"),
    Output("receipt-parse-trigger", "children"),
    Input("receipt-upload", "contents"),
    State("receipt-upload", "filename"),
    prevent_initial_call=True,
)
def process_receipt(contents, filename):
    """Parse receipt image with Gemini vision model; write result to store."""
    if not contents:
        return dash.no_update, dash.no_update
    try:
        _, b64 = contents.split(",", 1)
        image_bytes = base64.b64decode(b64, validate=True)
    except ValueError:  # includes binascii.Error from a bad base64 payload
        return {"error": "Could not read the uploaded file. Try uploading the image again."}, html.Div()
    mime = "image/png" if filename and filename.lower().endswith(".png") else "image/jpeg"
    try:
        receipt = parse_receipt(image_bytes, mime_type=mime)
    except ReceiptScanError as exc:
        return {"error": str(exc)}, html.Div()
    if receipt is None:
        return {"error": "Could not parse this receipt. Try a clearer photo."}, html.Div()
    return {
        "merchant": receipt.merchant,
        "date": receipt.date,
        "total": receipt.total,
        "items": [
            {"description": it.description, "amount": it.amount, "category": it.category}
            for it in receipt.items
        ],
    }, html.Div()


@callback(
    Output("receipt-review-section", "children"),
    Output("receipt-edit-store", "data"),          # initialise edit store from parsed data
    Input("receipt-parsed-store", "data"),
)
def render_review(store_data):
    """Sole owner of receipt-review-section. Also seeds the edit store."""
    if not store_data:
        return html.Div(), None
    if "error" in store_data:
        return dbc.Alert(store_data["error"], color="danger"), None

    items_table = dash_table.DataTable(
        id="receipt-items-table",
        data=store_data["items"],
        columns=[
            {"name": "Description", "id": "description", "editable": True},
            {"name": "Amount (€)", "id": "amount", "editable": True, "type": "numeric"},
            {"name": "Category", "id": "category", "editable": True, "presentation": "dropdown"},
        ],
        dropdown={
            "category": {
                "options": [{"label": c, "value": c} for c in CATEGORIES],
                "clearable": False,
            }
        },
        editable=True,
        row_deletable=True,
        style_cell={"fontSize": "13px", "padding": "6px"},
        style_table={"overflowX": "auto"},
        style_data_conditional=[
            {"if": {"state": "active"}, "backgroundColor": "#f0fdfa", "border": "1px solid #14b8a6"},
        ],
    )

    return (
        html.Div([
            dbc.Row([
                dbc.Col([html.Label("Store", className="small fw-semibold"),
                         dbc.Input(id="receipt-merchant", value=store_data["merchant"])], md=4),
                dbc.Col([
                    html.Label("Date", className="small fw-semibold"),
                    dbc.InputGroup([
                        dbc.Input(id="receipt-date", value=store_data["date"]),
                        dbc.Button("Today", id="receipt-use-today-btn", color="secondary",
                                   outline=True, size="sm", n_clicks=0),
                    ]),
                ], md=4),
                dbc.Col([html.Label("Total (€)", className="small fw-semibold"),
                         dbc.Input(id="receipt-total", value=str(store_data["total"]), type="number")], md=4),
            ], className="mb-3"),
            html.H6("Line items", className="mb-2"),
            html.P("Edit cells · pick category from dropdown · × to remove a row",
                   className="text-muted small mb-2"),
            items_table,
        ]),
        # Seed edit store with the parsed data
        {
            "merchant": store_data["merchant"],
            "date": store_data["date"],
            "total": store_data["total"],
            "items": store_data["items"],
        },
    )


@callback(
    Output("receipt-edit-store", "data", allow_duplicate=True),
    Input("receipt-items-table", "data"),
    Input("receipt-merchant", "value"),
    Input("receipt-date", "value"),
    Input("receipt-total", "value"),
    State("receipt-edit-store", "data"),
    prevent_initial_call=True,
)
def sync_edits(items, merchant, date, total, current_edit):
    """Keep edit store in sync with whatever the user changes in the form."""
    if current_edit is None:
        return dash.no_update
    return {
        **current_edit,
        "items": items if items is not None else current_edit.get("items", []),
        "merchant": merchant or current_edit.get("merchant", ""),
        "date": date or current_edit.get("date", ""),
        "total": total if total is not None else current_edit.get("total", 0),
    }


@callback(
    Output("receipt-date", "value", allow_duplicate=True),
    Input("receipt-use-today-btn", "n_clicks"),
    prevent_initial_call=True,
)
def use_today_date(n_clicks):
    """Set the date field to today when the user clicks Today."""
    if not n_clicks:
        return dash.no_update
    return _date.today().isoformat()


@callback(
    Output("receipt-actions", "style"),
    Input("receipt-parsed-store", "data"),
)
def show_actions(data):
    """Show static action buttons only when a parsed receipt is available."""
    if data and "error" not in data:
        return {"display": "flex"}
    return {"display": "none"}


@callback(
    Output("receipt-date-modal", "is_open"),
    Output("receipt-date-modal-body", "children"),
    Input("receipt-confirm-btn", "n_clicks"),
    Input("receipt-date-edit-btn", "n_clicks"),
    Input("receipt-date-confirm-btn", "n_clicks"),
    State("receipt-edit-store", "data"),
    State("receipt-parsed-store", "data"),
    prevent_initial_call=True,
)
def toggle_date_modal(confirm_clicks, edit_clicks, save_clicks, edit_data, parsed_data):
    """Open the date check when Confirm & Save is clicked; close it on either modal button."""
    if dash.ctx.triggered_id != "receipt-confirm-btn":
        return False, dash.no_update
    if not confirm_clicks:
        return dash.no_update, dash.no_update

    data = edit_data or parsed_data
    if not data or "error" in data:
        return False, dash.no_update

    iso = str(data.get("date") or "").strip()
    try:
        pretty = _date.fromisoformat(iso).strftime("%A, %d %B %Y")
    except ValueError:
        pretty = iso or "(no date)"

    body = [
        html.P("This receipt will be saved with the date:", className="mb-1"),
        html.H4(pretty, className="fw-bold"),
    ]
    if date_needs_attention(iso):
        body.append(dbc.Alert(
            "This date is in the future or more than 30 days ago. "
            "Fine for an older receipt, but double-check it was read correctly.",
            color="warning", className="mb-0 mt-2",
        ))
    return True, body


DOUBLE_CLICK_SECONDS = 5      # the same receipt saved this recently is a double click
_SAVE_LOCK = threading.Lock()


def _just_saved(merchant, date, total) -> bool:
    wanted_merchant = normalize_merchant(merchant)
    return any(
        row.get("source") == "receipt_scan" and row["date"] == date
        and normalize_merchant(row.get("merchant")) == wanted_merchant
        and round(row["amount"], 2) == round(total, 2)
        and is_recent(row.get("timestamp"), DOUBLE_CLICK_SECONDS)
        for row in fetch_expenses()
    )


@callback(
    Output("receipt-save-result", "children"),
    Output("receipt-recent-list", "children"),
    Output("receipt-parsed-store", "data", allow_duplicate=True),
    Input("receipt-date-confirm-btn", "n_clicks"),
    State("receipt-edit-store", "data"),
    State("receipt-parsed-store", "data"),   # fallback if edit store not yet populated
    prevent_initial_call=True,
)
def save_receipt(n_clicks, edit_data, parsed_data):
    """Save using data from the edit store (no dynamic States needed)."""
    if not n_clicks:
        return dash.no_update, dash.no_update, dash.no_update

    data = edit_data or parsed_data
    if not data or "error" in data:
        return (
            dbc.Alert("No receipt data to save.", color="warning", dismissable=True),
            dash.no_update,
            dash.no_update,
        )

    try:
        merchant = (str(data.get("merchant") or "Unknown")).strip()
        date = (str(data.get("date") or "")).strip()
        try:
            if _date.fromisoformat(date).isoformat() != date:
                raise ValueError("Expected YYYY-MM-DD")
        except ValueError:
            return (
                dbc.Alert(f"Date '{date}' is not valid. Use YYYY-MM-DD or click Today.",
                          color="warning", dismissable=True),
                dash.no_update,
                dash.no_update,
            )
        try:
            total_val = float(data.get("total") or 0)
        except (TypeError, ValueError):
            total_val = 0.0        # the AI returned something like "N/A": same warning as a missing total
        if not total_val > 0 or total_val == float("inf"):
            return (
                dbc.Alert("The receipt total must be above 0. Please correct it before saving.",
                          color="warning", dismissable=True),
                dash.no_update,
                dash.no_update,
            )
        with _SAVE_LOCK:      # a double click on "Date is correct" must not save the receipt twice
            if _just_saved(merchant, date, total_val):
                return (
                    dbc.Alert("Already saved a moment ago.", color="info", dismissable=True),
                    dash.no_update,
                    dash.no_update,
                )
            items = data.get("items") or []

            item_cats = [str(item.get("category") or "Miscellaneous") for item in items]
            parent_category = Counter(item_cats).most_common(1)[0][0] if item_cats else "Miscellaneous"

            parent_id = insert_expense(
                amount=total_val,
                category=parent_category,
                description=f"Receipt: {merchant}",
                merchant=merchant,
                date=date,
                source="receipt_scan",
            )
            for item in items:
                insert_expense_item(
                    parent_id=parent_id,
                    amount=float(item.get("amount") or 0),
                    description=str(item.get("description") or ""),
                    category=str(item.get("category") or "Miscellaneous"),
                )

        recent = _recent_saves()
        return (
            dbc.Alert(
                f"Saved — #{parent_id} · {merchant} · €{total_val:.2f} · {len(items)} items · {date}",
                color="success", dismissable=True,
            ),
            recent,
            None,   # clear store → render_review hides form + show_actions hides buttons
        )
    except Exception as exc:
        return (
            dbc.Alert(f"Save failed: {exc}", color="danger", dismissable=True),
            dash.no_update,
            dash.no_update,
        )


@callback(
    Output("receipt-parsed-store", "data", allow_duplicate=True),
    Input("receipt-cancel-btn", "n_clicks"),
    prevent_initial_call=True,
)
def cancel_receipt(n_clicks):
    if not n_clicks:
        return dash.no_update
    return None


def _recent_saves():
    # newest save first, regardless of the receipt's own date
    scans = [r for r in fetch_expenses() if r.get("source") == "receipt_scan"]
    rows = sorted(scans, key=lambda r: r["id"], reverse=True)[:5]
    if not rows:
        return html.P("No saved receipts yet.", className="text-muted small")

    def _fmt(iso):
        try:
            y, m, d = iso.split("-")
            return f"{d}/{m}/{y}"
        except Exception:
            return iso

    return dbc.Table(
        [
            html.Thead(html.Tr([html.Th("Date"), html.Th("Store"), html.Th("Amount"), html.Th("Items")])),
            html.Tbody([
                html.Tr([
                    html.Td(_fmt(r["date"]), className="text-muted small"),
                    html.Td(r.get("merchant") or "—"),
                    html.Td(f"€{r['amount']:.2f}", className="fw-semibold"),
                    html.Td(r["description"]),
                ])
                for r in rows
            ]),
        ],
        hover=True, responsive=True, size="sm",
    )
