# pages/backup.py
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import dash
import dash_bootstrap_components as dbc
from dash import Input, Output, callback, html

from expense_tracker_agent.paths import backup_dir, backup_log_file

dash.register_page(__name__, path="/backup", name="Backup")

_BACKUP_DIR = backup_dir()
_LOG_FILE = backup_log_file()
_SCRIPT = Path(__file__).parents[1] / "scripts" / "backup_db.py"
_TEAL = "#0f766e"
_CARD_STYLE = {"borderTop": f"3px solid {_TEAL}", "borderRadius": "8px"}


def _latest_backup(prefix: str) -> tuple[str, str]:
    """(date_str, filename) of the newest local backup named '<prefix>_YYYY-MM-DD.db'.

    Only dated names count, so a stray file such as 'expenses_manual.db' (which sorts after
    every dated name) can never hide the real latest backup. If no file has a valid date, the
    last file by name is shown by its stem; with no files at all the result is ('Never', '').
    """
    if not _BACKUP_DIR.exists():
        return "Never", ""
    files = sorted(_BACKUP_DIR.glob(f"{prefix}_*.db"))
    if not files:
        return "Never", ""
    dated = []
    for f in files:
        try:
            dated.append((datetime.strptime(f.stem[len(prefix) + 1:], "%Y-%m-%d"), f))
        except ValueError:
            continue
    if dated:
        day, latest = max(dated, key=lambda pair: pair[0])
        return day.strftime("%d %b %Y"), latest.name
    return files[-1].stem, files[-1].name


def _last_local_backup() -> tuple[str, str]:
    """Return (date_str, filename) of the most recent local expenses backup, or ('Never', '')."""
    return _latest_backup("expenses")


def _last_local_trips_backup() -> tuple[str, str]:
    """Return (date_str, filename) of the most recent local trips backup, or ('Never', '')."""
    return _latest_backup("trips")


def _last_gdrive_backup() -> str:
    """Parse the log file and return the timestamp of the last GDrive upload, or 'Never'."""
    if not _LOG_FILE.exists():
        return "Never"
    try:
        lines = _LOG_FILE.read_text(errors="replace").splitlines()
        for line in reversed(lines):
            if "Google Drive:" in line and ("uploaded" in line or "updated" in line):
                # Log line format: "2026-07-01 02:00:05,123  INFO  Google Drive: uploaded ..."
                ts = line.split("  ")[0].strip()
                dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S,%f")
                return dt.strftime("%d %b %Y %H:%M")
        return "Never"
    except Exception:
        return "Unknown"


def _status_card(title: str, value: str, sub: str = "", ok: bool = True):
    colour = _TEAL if ok else "#dc3545"
    card_style = {"borderTop": f"3px solid {colour}", "borderRadius": "8px"}
    children = [
        html.P(title, className="text-muted small mb-1"),
        html.H5(value, className="mb-0"),
    ]
    if sub:
        children.append(html.Small(sub, className="text-muted"))
    return dbc.Col(dbc.Card(dbc.CardBody(children), style=card_style), md=3)


def _build_status():
    local_date, local_file = _last_local_backup()
    trips_date, trips_file = _last_local_trips_backup()
    gdrive_date = _last_gdrive_backup()
    local_ok = local_date != "Never"
    trips_ok = trips_date != "Never"
    gdrive_ok = gdrive_date not in ("Never", "Unknown")
    return dbc.Row([
        _status_card("Last Expenses Backup", local_date, local_file, ok=local_ok),
        _status_card("Last Trips Backup", trips_date, trips_file, ok=trips_ok),
        _status_card("Last Google Drive Backup", gdrive_date, ok=gdrive_ok),
        _status_card(
            "Backup Location",
            "Local + Google Drive",
            str(_BACKUP_DIR),
            ok=True,
        ),
    ], className="g-3")


def _schedule_info(platform: str = sys.platform) -> tuple[str, str | None]:
    """(text, command to install the schedule or None) for this platform."""
    if platform == "darwin":
        return "Runs daily at 02:00 via macOS launchd.", "bash scripts/install_backup_schedule.sh"
    return ("Runs daily on the server via cron (typically 02:00). Set it up as described in "
            "docs/deploy-oracle.md, section 'Nightly backups'."), None


def _schedule_card():
    text, command = _schedule_info()
    children = [
        html.H6("Schedule", className="fw-semibold mb-2"),
        html.P(text, className="text-muted small mb-2"),
    ]
    if command:
        children += [
            dbc.Row([dbc.Col(html.Code(command, style={"fontSize": "13px"}))], className="mb-1"),
            html.Small("Run the above once from the project root to install the schedule.",
                       className="text-muted"),
        ]
    return dbc.Card(dbc.CardBody(children), style=_CARD_STYLE)


layout = html.Div([
    html.H5("Backup", className="mb-1"),
    html.P("Database is backed up daily at 02:00. Run a manual backup anytime.",
           className="text-muted mb-4"),

    # Status cards
    dbc.Card(dbc.CardBody([
        html.H6("Backup Status", className="fw-semibold mb-3"),
        html.Div(id="backup-status-cards", children=_build_status()),
    ]), className="mb-4", style=_CARD_STYLE),

    # Manual backup
    dbc.Card(dbc.CardBody([
        html.H6("Manual Backup", className="fw-semibold mb-2"),
        html.P(
            "Copies the database to the local backup folder and uploads to Google Drive.",
            className="text-muted small mb-3",
        ),
        dbc.Row([
            dbc.Col(
                dbc.Button("Back Up Now", id="backup-run-btn", color="primary", n_clicks=0),
                width="auto",
            ),
            dbc.Col(
                dbc.Button("Local Only", id="backup-local-btn", color="outline-secondary",
                           n_clicks=0),
                width="auto",
            ),
        ], className="g-2 mb-3"),
        html.Div(id="backup-run-output"),
    ]), className="mb-4", style=_CARD_STYLE),

    _schedule_card(),
])


def _run_backup(local_only: bool) -> tuple[bool, str]:
    cmd = [sys.executable, str(_SCRIPT)]
    if local_only:
        cmd.append("--local")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        output = (result.stdout + result.stderr).strip()
        return result.returncode == 0, output or "Backup complete."
    except subprocess.TimeoutExpired:
        return False, "Backup timed out after 300 seconds."
    except Exception as exc:
        return False, f"Error: {exc}"


@callback(
    Output("backup-run-output", "children"),
    Output("backup-status-cards", "children"),
    Input("backup-run-btn", "n_clicks"),
    Input("backup-local-btn", "n_clicks"),
    prevent_initial_call=True,
)
def run_backup(n_full, n_local):
    local_only = dash.callback_context.triggered_id == "backup-local-btn"
    ok, message = _run_backup(local_only)
    alert = dbc.Alert(
        message,
        color="success" if ok else "danger",
        dismissable=True,
        className="small",
        style={"whiteSpace": "pre-wrap"},
    )
    return alert, _build_status()
