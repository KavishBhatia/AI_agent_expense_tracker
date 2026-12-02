# tests/test_paths.py
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import expense_tracker_agent.db as db_module
import expense_tracker_agent.trip_db as trip_db_module
from expense_tracker_agent.paths import PROJECT_ROOT, resolve_db_path

REPO = Path(__file__).resolve().parents[1]


class TestResolveDbPath(unittest.TestCase):
    def test_project_root_is_the_repository(self):
        self.assertEqual(PROJECT_ROOT, REPO)
        self.assertTrue((PROJECT_ROOT / "pyproject.toml").exists())

    def test_default_is_anchored_to_the_project_root_not_the_working_directory(self):
        path = resolve_db_path("SOME_UNSET_VAR", "expenses.db", environ={})
        self.assertEqual(path, REPO / "expenses.db")
        self.assertTrue(path.is_absolute())

    def test_env_override_wins(self):
        path = resolve_db_path("X", "expenses.db", environ={"X": "/tmp/somewhere/my.db"})
        self.assertEqual(path, Path("/tmp/somewhere/my.db").resolve())

    def test_env_override_expands_the_home_directory(self):
        path = resolve_db_path("X", "expenses.db", environ={"X": "~/data/e.db"})
        self.assertEqual(path, (Path.home() / "data" / "e.db").resolve())

    def test_relative_override_is_made_absolute(self):
        path = resolve_db_path("X", "expenses.db", environ={"X": "rel/e.db"})
        self.assertTrue(path.is_absolute())
        self.assertEqual(path.name, "e.db")

    def test_blank_override_is_ignored(self):
        for blank in ("", "   "):
            self.assertEqual(resolve_db_path("X", "expenses.db", environ={"X": blank}),
                             REPO / "expenses.db")

    def test_uses_the_process_environment_by_default(self):
        os.environ["TEST_PATHS_VAR"] = "/tmp/from-env.db"
        self.addCleanup(os.environ.pop, "TEST_PATHS_VAR", None)
        self.assertEqual(resolve_db_path("TEST_PATHS_VAR", "expenses.db"),
                         Path("/tmp/from-env.db").resolve())


class TestModuleDefaults(unittest.TestCase):
    """The module constants, resolved at import time in a fresh interpreter."""

    def _run(self, code: str, cwd: Path, extra_env=None) -> str:
        env = {k: v for k, v in os.environ.items()
               if k not in ("EXPENSE_DB_PATH", "TRIPS_DB_PATH")}
        env["PYTHONPATH"] = str(REPO)
        env.update(extra_env or {})
        out = subprocess.run([sys.executable, "-I", "-c", code], cwd=cwd, env=env,
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def test_databases_are_found_from_any_working_directory(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            code = ("import sys; sys.path.insert(0, %r);"
                    "import expense_tracker_agent.db as d, expense_tracker_agent.trip_db as t;"
                    "print(d.DB_PATH); print(t.TRIP_DB_PATH)") % str(REPO)
            lines = self._run(code, Path(elsewhere)).splitlines()
        self.assertEqual(lines, [str(REPO / "expenses.db"), str(REPO / "trips.db")])

    def test_env_vars_override_both_databases(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = ("import sys; sys.path.insert(0, %r);"
                    "import expense_tracker_agent.db as d, expense_tracker_agent.trip_db as t;"
                    "print(d.DB_PATH); print(t.TRIP_DB_PATH)") % str(REPO)
            lines = self._run(code, Path(tmp), {
                "EXPENSE_DB_PATH": str(Path(tmp) / "e.db"),
                "TRIPS_DB_PATH": str(Path(tmp) / "t.db"),
            }).splitlines()
            self.assertEqual(lines, [str(Path(tmp).resolve() / "e.db"), str(Path(tmp).resolve() / "t.db")])


class TestTestSuiteNeverTouchesRealData(unittest.TestCase):
    """conftest points the databases at a temporary folder before the app modules are
    imported (importing them runs init_db), so running the tests cannot migrate or modify
    the real expenses.db / trips.db."""

    def test_default_expense_db_is_not_the_real_one(self):
        self.assertNotEqual(db_module.DB_PATH, REPO / "expenses.db")
        self.assertNotIn(str(REPO), str(db_module.DB_PATH))

    def test_default_trips_db_is_not_the_real_one(self):
        self.assertNotEqual(trip_db_module.TRIP_DB_PATH, REPO / "trips.db")
        self.assertNotIn(str(REPO), str(trip_db_module.TRIP_DB_PATH))

    def test_both_live_in_a_temporary_directory(self):
        tmp = Path(tempfile.gettempdir()).resolve()
        for path in (db_module.DB_PATH, trip_db_module.TRIP_DB_PATH):
            self.assertTrue(path.resolve().is_relative_to(tmp) or "pytest" in str(path), path)


if __name__ == "__main__":
    unittest.main()
