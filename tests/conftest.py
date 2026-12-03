# conftest.py — patches dash.register_page so page modules can be imported in tests
#
# Dash 4.x raises PageError if register_page() is called outside an app context.
# The patch must be active during pytest *collection* (import time), before any
# session-scoped fixture would run — so we apply it at module level here.

import atexit as _atexit
import os as _os
import shutil as _shutil
import tempfile as _tempfile
from pathlib import Path as _Path
from unittest.mock import patch as _patch

# Importing the app modules runs init_db() (expense_tracker_agent.tools does it at import
# time), so the databases must point at a throwaway folder BEFORE the first import:
# otherwise running the tests would migrate the real expenses.db / trips.db.
_TEST_DB_DIR = _tempfile.mkdtemp(prefix="expense_tracker_tests_")
_os.environ["EXPENSE_DB_PATH"] = str(_Path(_TEST_DB_DIR) / "expenses.db")
_os.environ["TRIPS_DB_PATH"] = str(_Path(_TEST_DB_DIR) / "trips.db")
_atexit.register(_shutil.rmtree, _TEST_DB_DIR, ignore_errors=True)

# The tests must not depend on the developer's login settings, neither from the shell nor from
# .env (load_dotenv never overrides a variable that already exists, even an empty one).
for _name in ("APP_ENV", "APP_USERNAME", "APP_PASSWORD_HASH", "SECRET_KEY"):
    _os.environ[_name] = ""

_register_page_patcher = _patch("dash.register_page", return_value=None)
_register_page_patcher.start()


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_backup_llm_key(monkeypatch):
    """Tests must never call the backup AI (Groq), even if a real key is in the environment."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


@pytest.fixture
def real_app():
    """The real Dash app module (`app.py`), imported without disturbing other tests.

    Dash re-imports every page module when the app is created. Tests that did
    `from pages.x import ...` at collection time and then `patch("pages.x.name")` would patch the
    new module object instead of the one their functions belong to. So the page modules that
    were already imported are put back into sys.modules after the app import.
    """
    import importlib
    import sys

    saved = {k: v for k, v in sys.modules.items() if k == "pages" or k.startswith("pages.")}
    try:
        module = importlib.import_module("app")
    finally:
        sys.modules.update(saved)
    return module
