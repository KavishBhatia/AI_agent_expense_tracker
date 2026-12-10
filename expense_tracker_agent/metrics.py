"""Prometheus metrics for the app: GET /metrics, scraped by a local agent, never by the public.

Labels only take values from fixed lists below, so user input can never create new series
or leak into the output. The app runs one gunicorn worker, so a plain registry is enough.
"""
import hmac
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Mapping, Optional

from flask import Flask, Response, request
from prometheus_client import (CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram,
                               generate_latest)
from prometheus_client.core import GaugeMetricFamily

PROVIDERS = ("gemini", "groq", "offline")
ROUTES = ("chat", "api_expense")
SOURCES = ("manual", "ai_chat", "chat_offline", "chat_backup_ai", "chat_reviewed", "apple_pay",
           "csv_import", "receipt_scan", "recurring")
MIN_TOKEN_LENGTH = 32
BACKUP_GLOB = "expenses_*.db"


class _BackupCollector:
    """Reads the newest expenses backup's time at scrape time, so no job has to report it."""

    def __init__(self, backup_dir):
        self._dir = backup_dir

    def collect(self):
        newest = 0.0
        try:
            directory = self._dir() if callable(self._dir) else self._dir
            newest = max((f.stat().st_mtime for f in Path(directory).glob(BACKUP_GLOB)), default=0.0)
        except OSError:
            newest = 0.0
        gauge = GaugeMetricFamily("expenseai_newest_backup_file_timestamp",
                                  "Unix time of the newest expenses backup file (0 = none); a file is not proof the backup finished")
        gauge.add_metric([], newest)
        yield gauge


class Metrics:
    def __init__(self, registry: CollectorRegistry, backup_dir):
        self.registry = registry
        self._replies = Counter("expenseai_chat_replies", "Chat replies by the model that produced them",
                                ["provider"], registry=registry)
        self._seconds = Histogram("expenseai_request_seconds", "Time to handle a request",
                                  ["route"], registry=registry)
        self._added = Counter("expenseai_expenses_added", "Expenses saved, by source",
                              ["source"], registry=registry)
        self._duplicates = Counter("expenseai_duplicate_blocked", "Possible duplicates that were not saved",
                                   registry=registry)
        registry.register(_BackupCollector(backup_dir))

    def chat_reply(self, provider: str) -> None:
        if provider not in PROVIDERS:
            raise ValueError(f"unknown provider: {provider!r}")
        self._replies.labels(provider).inc()

    @contextmanager
    def timed(self, route: str):
        if route not in ROUTES:
            raise ValueError(f"unknown route: {route!r}")
        start = time.perf_counter()
        try:
            yield
        finally:
            self._seconds.labels(route).observe(time.perf_counter() - start)

    def expense_added(self, source: str) -> None:
        self._added.labels(source if source in SOURCES else "other").inc()

    def duplicate_blocked(self) -> None:
        self._duplicates.inc()


def _default_backup_dir():
    from expense_tracker_agent.paths import backup_dir
    return backup_dir()


REGISTRY = CollectorRegistry()
METRICS = Metrics(REGISTRY, backup_dir=_default_backup_dir)


class MetricsConfigError(RuntimeError):
    pass


def init_metrics(server: Flask, metrics: Optional[Metrics] = None,
                 env: Optional[Mapping[str, str]] = None) -> None:
    """Add GET /metrics.

    A request that came through the proxy (it has X-Forwarded-For) always gets 404. If
    METRICS_TOKEN is set, the scraper must also send it as a Bearer token.
    """
    target = metrics or METRICS
    env = os.environ if env is None else env
    token = env.get("METRICS_TOKEN", "").strip()
    if token and len(token) < MIN_TOKEN_LENGTH:
        raise MetricsConfigError(f"METRICS_TOKEN must be at least {MIN_TOKEN_LENGTH} characters "
                                 "(create one with scripts/make_token.py)")

    def view():
        if request.headers.get("X-Forwarded-For"):
            return Response("not found", status=404, mimetype="text/plain")
        if token:
            scheme, _, given = request.headers.get("Authorization", "").partition(" ")
            if scheme.lower() != "bearer" or not hmac.compare_digest(given.strip().encode(), token.encode()):
                return Response("unauthorized", status=401, mimetype="text/plain")
        return Response(generate_latest(target.registry), headers={"Content-Type": CONTENT_TYPE_LATEST})

    server.add_url_rule("/metrics", "metrics", view, methods=["GET"])
