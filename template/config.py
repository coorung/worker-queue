"""Settings loaded from environment variables.

Each service (Producer, Worker) reads the same env vars so docker-compose
can wire them together with one .env file.
"""
from __future__ import annotations

import os
from dataclasses import dataclass


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    return int(raw) if raw is not None and raw != "" else default


def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    return float(raw) if raw is not None and raw != "" else default


@dataclass(frozen=True)
class Settings:
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    queue_name: str = os.getenv("QUEUE_NAME", "jobs")
    dedup_key: str = os.getenv("DEDUP_KEY", "jobs:seen")
    dedup_ttl_seconds: int = _env_int("DEDUP_TTL_SECONDS", 60 * 60 * 24 * 3)

    poll_interval_seconds: float = _env_float("POLL_INTERVAL_SECONDS", 35.0)
    poll_jitter_seconds: float = _env_float("POLL_JITTER_SECONDS", 10.0)

    request_min_delay: float = _env_float("REQUEST_MIN_DELAY", 0.5)
    request_max_delay: float = _env_float("REQUEST_MAX_DELAY", 1.5)
    request_timeout: float = _env_float("REQUEST_TIMEOUT", 10.0)

    max_retries: int = _env_int("MAX_RETRIES", 3)
    retry_backoff_seconds: float = _env_float("RETRY_BACKOFF_SECONDS", 5.0)
    visibility_timeout: int = _env_int("VISIBILITY_TIMEOUT", 120)

    log_level: str = os.getenv("LOG_LEVEL", "INFO")

    @classmethod
    def load(cls) -> "Settings":
        return cls()
