"""Run settings read from the environment (local defaults are safe: loopback, no debug)."""
from typing import Mapping

_TRUE = {"1", "true", "yes", "on"}


def run_settings(env: Mapping[str, str]) -> dict:
    raw_port = env.get("PORT", "8050")
    try:
        port = int(raw_port)
    except ValueError:
        raise ValueError(f"PORT must be a number, got {raw_port!r}") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"PORT must be between 1 and 65535, got {port}")
    return {
        "host": env.get("HOST", "127.0.0.1"),
        "port": port,
        "debug": env.get("APP_DEBUG", "").strip().lower() in _TRUE,
    }
