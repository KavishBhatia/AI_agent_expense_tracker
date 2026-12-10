"""Grafana Alloy sidecar: sends /metrics to Grafana Cloud. Optional, memory-capped, no secrets in the repo."""
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
CONFIG = (ROOT / "alloy" / "config.alloy").read_text()
CONFIG_CODE = "\n".join(l for l in CONFIG.splitlines() if not l.lstrip().startswith("//"))
ALLOY = COMPOSE["services"]["alloy"]


def test_alloy_is_optional_so_the_app_never_depends_on_it():
    assert ALLOY["profiles"] == ["metrics"]
    assert "alloy" not in COMPOSE["services"]["app"].get("depends_on", [])
    assert "alloy" not in COMPOSE["services"]["caddy"].get("depends_on", [])


def test_image_is_pinned_to_a_version_not_latest():
    assert re.fullmatch(r"grafana/alloy:v\d+\.\d+\.\d+", ALLOY["image"])


def test_memory_is_capped_so_it_cannot_starve_the_app_on_the_small_server():
    assert ALLOY["mem_limit"] == "192m"
    assert ALLOY["environment"]["GOMEMLIMIT"] == "150MiB"


def test_alloy_gets_only_its_own_variables_not_the_whole_env_file():
    assert "env_file" not in ALLOY
    assert set(ALLOY["environment"]) == {"GOMEMLIMIT", "GRAFANA_CLOUD_URL", "GRAFANA_CLOUD_USER",
                                         "GRAFANA_CLOUD_TOKEN", "METRICS_TOKEN"}


def test_alloy_publishes_no_port_and_restarts_with_log_rotation():
    assert "ports" not in ALLOY
    assert ALLOY["restart"] == "unless-stopped"
    assert ALLOY["logging"]["options"]["max-size"] == "10m"


def test_usage_reporting_is_off_and_config_is_mounted_read_only():
    command = " ".join(ALLOY["command"])
    assert "--disable-reporting" in command
    assert any(v.startswith("./alloy/config.alloy:") and v.endswith(":ro") for v in ALLOY["volumes"])


def test_scrapes_the_app_metrics_over_the_internal_network_every_minute():
    assert '"__address__" = "app:8050"' in CONFIG_CODE
    assert 'metrics_path    = "/metrics"' in CONFIG_CODE or 'metrics_path = "/metrics"' in CONFIG_CODE
    assert re.search(r'scrape_interval\s*=\s*"60s"', CONFIG_CODE)


def test_every_secret_comes_from_the_environment_never_the_file():
    for name in ("GRAFANA_CLOUD_URL", "GRAFANA_CLOUD_USER", "GRAFANA_CLOUD_TOKEN", "METRICS_TOKEN"):
        assert f'sys.env("{name}")' in CONFIG_CODE
    assert "glc_" not in CONFIG and "grafana.net" not in CONFIG


def test_compose_reads_variables_from_dotenv_and_has_no_literal_secret():
    text = (ROOT / "docker-compose.yml").read_text()
    for name in ("GRAFANA_CLOUD_URL", "GRAFANA_CLOUD_USER", "GRAFANA_CLOUD_TOKEN", "METRICS_TOKEN"):
        assert "${%s" % name in text
    assert "glc_" not in text and "grafana.net" not in text


def test_env_example_documents_the_optional_variables_without_values():
    example = (ROOT / ".env.example").read_text()
    for name in ("COMPOSE_PROFILES", "GRAFANA_CLOUD_URL", "GRAFANA_CLOUD_USER", "GRAFANA_CLOUD_TOKEN",
                 "METRICS_TOKEN"):
        assert name in example
    assert "glc_" not in example


def test_grafana_token_downloads_cannot_be_committed():
    ignored = subprocess.run(["git", "check-ignore", "-q", ".grafana_token.json"], cwd=ROOT).returncode
    assert ignored == 0


def test_the_repo_contains_no_grafana_token():
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True,
                             text=True).stdout.split("\0")
    hits = []
    for name in tracked:
        if not name:
            continue
        path = ROOT / name
        if path.suffix in {".png", ".db", ".lock", ".ipynb"} or not path.is_file():
            continue
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        if re.search(r"glc_[A-Za-z0-9+/=_-]{20,}", text):
            hits.append(name)
    assert hits == []


DOCS = (ROOT / "docs" / "deploy-oracle.md").read_text()
METRICS_DOCS = DOCS[DOCS.index("### Send the metrics to Grafana Cloud"):]


def test_docs_switch_off_stops_the_container_because_removing_the_profile_does_not():
    assert "docker compose --profile metrics stop alloy" in METRICS_DOCS


def test_token_scope_is_spelled_the_same_everywhere():
    example = (ROOT / ".env.example").read_text()
    assert "set:alloy-data-write" in example and "set:alloy-data-write" in METRICS_DOCS
    assert not re.search(r"(?<!set:)alloy-data-write", example + METRICS_DOCS)


def test_docs_heading_is_separated_from_the_list_above():
    before = DOCS[:DOCS.index("### Send the metrics to Grafana Cloud")]
    assert before.endswith("\n\n")


def test_docs_warn_about_spaces_in_metrics_token():
    assert "no spaces" in METRICS_DOCS.lower()
