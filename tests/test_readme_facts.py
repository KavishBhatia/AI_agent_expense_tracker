"""README facts that go stale: file names it lists, settings it documents, the test count."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text()
STRUCTURE = README.split("## Project structure", 1)[1].split("## Tests", 1)[0]


def test_every_backend_module_is_named_in_the_project_structure():
    for module in (ROOT / "expense_tracker_agent").glob("*.py"):
        if module.name != "__init__.py":
            assert module.name in STRUCTURE, f"{module.name} is missing from the README structure"


def test_monitoring_files_are_listed_in_the_structure():
    for name in ("alloy/", "grafana/"):
        assert name in STRUCTURE, name


def test_optional_monitoring_settings_are_documented():
    for var in ("METRICS_TOKEN", "COMPOSE_PROFILES", "GRAFANA_CLOUD_URL", "GRAFANA_CLOUD_USER",
                "GRAFANA_CLOUD_TOKEN"):
        assert var in README, var


def test_documented_test_count_is_close_to_the_real_one():
    collected = subprocess.run(["uv", "run", "pytest", "--collect-only", "-q"], cwd=ROOT,
                               capture_output=True, text=True).stdout
    real = int(re.search(r"(\d+) tests? collected", collected).group(1))
    badge = int(re.search(r"tests-(\d+)%20passed", README).group(1))
    assert badge == real, (badge, real)
    for rounded in re.findall(r"~?(\d[\d,]*) tests", README):
        assert abs(int(rounded.replace(",", "")) - real) <= 60, rounded


def test_apple_pay_row_tells_how_to_write_the_text_for_new_shops():
    assert "Amount at Merchant" in README


def test_monitoring_badges_use_the_same_flat_square_style():
    for label in ("Prometheus", "Grafana"):
        badges = [line for line in README.splitlines() if line.startswith(f"![{label}]")]
        assert len(badges) == 1, label
        assert "style=flat-square" in badges[0]
        assert "img.shields.io" in badges[0]
