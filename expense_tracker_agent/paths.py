"""Where the SQLite databases live.

They used to be opened relative to the working directory, so starting the app from another
folder silently created a second, empty database. They are now anchored to the project
folder, and can be moved with an environment variable (also settable in .env):

    EXPENSE_DB_PATH   path of expenses.db
    TRIPS_DB_PATH     path of trips.db
"""
import os
from pathlib import Path
from typing import Mapping, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def resolve_db_path(env_var: str, filename: str,
                    environ: Optional[Mapping[str, str]] = None) -> Path:
    """The override from `env_var` if set (and not blank), else `<project root>/<filename>`."""
    environ = os.environ if environ is None else environ
    override = (environ.get(env_var) or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return PROJECT_ROOT / filename
