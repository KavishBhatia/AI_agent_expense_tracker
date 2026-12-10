# app.py
import os
from pathlib import Path

import dash
import dash_bootstrap_components as dbc
from dash import Input, Output, State, callback, dcc, html
from dotenv import load_dotenv
from flask import request

load_dotenv()  # GOOGLE_API_KEY / GROQ_API_KEY from .env; never overrides real environment variables

from expense_tracker_agent import recurring
from expense_tracker_agent.auth import OPEN_PATHS, TOKEN_PATHS, init_auth
from expense_tracker_agent.db import init_db, migrate_from_csv
from expense_tracker_agent.paths import PROJECT_ROOT
from expense_tracker_agent.metrics import init_metrics
from expense_tracker_agent.shortcut import init_shortcut_api
from expense_tracker_agent.trip_db import init_trip_db

init_db()
migrate_from_csv(PROJECT_ROOT / "expenses.csv")
init_trip_db()
recurring.ensure_generated_today()  # add recurring expenses that fell due while the app was closed

app = dash.Dash(
    __name__,
    use_pages=True,
    external_stylesheets=[dbc.themes.BOOTSTRAP],
    suppress_callback_exceptions=True,
)
server = app.server
# Login first: a visitor who is not logged in must never reach any later hook (e.g. the recurring catch-up).
auth_config = init_auth(server, os.environ)
init_metrics(server, env=os.environ)  # GET /metrics for the local scraper (404 through the proxy)
init_shortcut_api(server, os.environ)  # POST /api/expense for the iOS Shortcut (off without API_TOKEN)

_TOAST_HIDDEN = {"position": "fixed", "bottom": "20px", "right": "20px",
                 "zIndex": 9999, "display": "none"}

navbar = dbc.Navbar(
    dbc.Container(
        [
            dbc.NavbarBrand("ExpenseAI", href="/", style={"color": "#ffffff", "fontWeight": "700", "fontSize": "18px"}),
            dbc.NavbarToggler(id="navbar-toggler"),
            dbc.Collapse(
                dbc.Nav(
                    [
                        dbc.NavLink("Dashboard",   href="/",        active="exact",
                                    style={"color": "#ccfbf1", "fontWeight": "500"}),
                        dbc.NavLink("Add Expense", href="/add",     active="exact",
                                    style={"color": "#ccfbf1", "fontWeight": "500"}),
                        dbc.NavLink("History",     href="/history", active="exact",
                                    style={"color": "#ccfbf1", "fontWeight": "500"}),
                        dbc.Button(
                            [
                                html.Span("☰"),
                                html.Span("Open tools drawer", className="visually-hidden"),
                            ],
                            id="tools-drawer-btn",
                            color="link",
                            title="Tools",
                            style={"color": "#ccfbf1", "fontSize": "1.2rem", "padding": "6px 10px"},
                            n_clicks=0,
                        ),
                    ],
                    navbar=True,
                    className="ms-auto gap-2",
                ),
                id="navbar-collapse",
                navbar=True,
            ),
        ],
        fluid=True,
    ),
    style={"boxShadow": "0 2px 8px rgba(0,0,0,0.15)"},
    className="mb-4 px-3 app-navbar",
)

app.layout = html.Div(
    [
        # Global stores — available to callbacks on any page
        dcc.Store(id="expense-deleted-store"),
        dcc.Store(id="last-deleted-store"),
        # ticks every second while the undo list is not empty; each tick drops entries older than 10 s
        dcc.Interval(id="undo-toast-timer", interval=1_000, n_intervals=0, disabled=True),
        dcc.Store(id="budget-updated-store"),
        dcc.Store(id="pending-del-expense-id"),
        # Confirm-delete modal for main expenses
        dbc.Modal([
            dbc.ModalHeader(dbc.ModalTitle("Delete expense?")),
            dbc.ModalBody(html.Div(id="confirm-del-expense-body",
                                   children="This will permanently delete the expense.")),
            dbc.ModalFooter([
                dbc.Button("Cancel", id="confirm-del-expense-cancel",
                           color="secondary", n_clicks=0),
                dbc.Button("Delete", id="confirm-del-expense-btn",
                           color="danger", n_clicks=0),
            ]),
        ], id="confirm-del-expense-modal", is_open=False),
        # Undo toast — always in DOM regardless of active page
        html.Div(
            id="undo-toast-container",
            style=_TOAST_HIDDEN,
            children=dbc.Alert(
                [
                    html.Span(id="undo-toast-text", className="me-3 small"),
                    dbc.Button("Undo", id="undo-expense-btn", size="sm", n_clicks=0,
                               style={"backgroundColor": "#0d9488", "borderColor": "#0d9488",
                                      "color": "#fff"}),
                ],
                color="dark",
                className="d-flex align-items-center mb-0 py-2 shadow",
            ),
        ),
        navbar,
        dbc.Offcanvas(
            dbc.Nav(
                [
                    dbc.NavLink("Trips", href="/trips", active="exact", className="mb-2",
                                style={"fontWeight": "500"}),
                    dbc.NavLink("Recurring", href="/recurring", active="exact", className="mb-2",
                                style={"fontWeight": "500"}),
                    dbc.NavLink("Set Budgets",  href="/budgets", active="exact", className="mb-2",
                                style={"fontWeight": "500"}),
                    dbc.NavLink("Import CSV",   href="/import",  active="exact", className="mb-2",
                                style={"fontWeight": "500"}),
                    dbc.NavLink("Scan Receipt", href="/scan",    active="exact", className="mb-2",
                                style={"fontWeight": "500"}),
                    dbc.NavLink("Backup",       href="/backup",  active="exact", className="mb-2",
                                style={"fontWeight": "500"}),
                    *([dbc.NavLink("Log out", href="/logout", external_link=True,
                                   style={"fontWeight": "500"})] if auth_config else []),
                ],
                vertical=True,
            ),
            id="tools-offcanvas",
            title="Tools",
            placement="end",
            is_open=False,
        ),
        dbc.Container(dash.page_container, fluid=False, className="pb-5"),
    ]
)


@callback(
    Output("navbar-collapse", "is_open"),
    Input("navbar-toggler", "n_clicks"),
    Input("_pages_location", "pathname"),
    State("navbar-collapse", "is_open"),
    prevent_initial_call=True,
)
def toggle_navbar(_n, _pathname, is_open):
    """Phone menu: the hamburger opens/closes the collapsed navbar, and a page change closes it."""
    if dash.callback_context.triggered_id == "_pages_location":
        return False
    return not is_open


@callback(
    Output("tools-offcanvas", "is_open"),
    Input("tools-drawer-btn", "n_clicks"),
    Input("_pages_location", "pathname"),
    State("tools-offcanvas", "is_open"),
    prevent_initial_call=True,
)
def toggle_tools_drawer(_n, _pathname, is_open):
    ctx = dash.callback_context
    if ctx.triggered_id == "_pages_location":
        return False
    return not is_open


@server.before_request
def _add_due_recurring_expenses():
    """First request of each day: add recurring expenses that have fallen due.

    Runs before any callback, so pages never render without them, and it also covers a
    long-running app passing midnight. Cheap after the first call of the day.
    """
    if request.path in OPEN_PATHS or request.path in TOKEN_PATHS:  # probes, login and token calls (not checked yet) do no data work
        return
    recurring.ensure_generated_today()


@server.get("/healthz")
def _healthz():
    """Liveness check for the host / uptime monitor. No data, no login."""
    return {"status": "ok"}


if __name__ == "__main__":
    from expense_tracker_agent.config import run_settings

    app.run(**run_settings(os.environ))
