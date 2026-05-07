"""BaseWorker: long-running consumer that processes jobs from Redis.

Subclass it and implement `process(job_payload)`. The base class handles:
  - blocking reservation with at-least-once delivery
  - retry-with-backoff on transient errors
  - dead-letter queue for poisoned jobs
  - delayed-job promotion (so retries actually fire)
  - orphan recovery on startup (in case the previous instance crashed)
  - graceful shutdown

Typical use:

    class MyWorker(BaseWorker):
        def process(self, payload):
            html = self.http.get(payload["url"]).text
            ...  # parse and persist

    if __name__ == "__main__":
        MyWorker.from_env().run()
"""
from __future__ import annotations

import logging
import signal
import time
from typing import Any, Optional

from .config import Settings
from .http_client import HttpSession
from .queue_client import RedisQueue


log = logging.getLogger(__name__)


class TransientError(Exception):
    """Raise from `process()` to force a retry with backoff."""


class PermanentError(Exception):
    """Raise from `process()` to skip retry and dead-letter immediately."""


class BaseWorker:
    name: str = "worker"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.queue = RedisQueue(
            redis_url=settings.redis_url,
            queue_name=settings.queue_name,
            max_retries=settings.max_retries,
            retry_backoff_seconds=settings.retry_backoff_seconds,
        )
        self.http = HttpSession(
            min_delay=settings.request_min_delay,
            max_delay=settings.request_max_delay,
            timeout=settings.request_timeout,
        )
        self._running = True
        self._last_promote = 0.0

    @classmethod
    def from_env(cls) -> "BaseWorker":
        return cls(Settings.load())

    # --- lifecycle hooks (override as needed) --------------------------
    def on_start(self) -> None:
        """Called once before the main loop. Open DB connections here."""

    def on_stop(self) -> None:
        """Called once after the main loop exits. Close resources here."""

    # --- override me ---------------------------------------------------
    def process(self, payload: dict[str, Any]) -> None:
        """Do the actual work for one job.

        Raise `TransientError` to retry with backoff.
        Raise `PermanentError` to dead-letter immediately.
        Any other exception is treated as transient.
        """
        raise NotImplementedError

    # --- main loop -----------------------------------------------------
    def run(self) -> None:
        logging.basicConfig(
            level=self.settings.log_level,
            format="%(asctime)s [%(levelname)s] %(name)s :: %(message)s",
        )
        signal.signal(signal.SIGINT, self._stop)
        signal.signal(signal.SIGTERM, self._stop)

        recovered = self.queue.recover_orphans(self.settings.visibility_timeout)
        if recovered:
            log.warning("[%s] recovered %d orphan job(s) from previous run", self.name, recovered)

        log.info("[%s] worker starting (id=%s)", self.name, self.queue.worker_id)
        try:
            self.on_start()
            while self._running:
                self._maybe_promote()
                job = self.queue.reserve(timeout=2)
                if job is None:
                    continue
                self._handle(job)
        finally:
            try:
                self.on_stop()
            finally:
                self.http.close()
        log.info("[%s] worker stopped", self.name)

    def _handle(self, job) -> None:
        started = time.time()
        try:
            self.process(job.payload)
        except PermanentError as exc:
            log.error("[%s] permanent failure: %s", self.name, exc)
            # Bump attempts past the limit so it goes straight to DLQ.
            job.attempts = self.settings.max_retries
            self.queue.fail(job, str(exc))
        except (TransientError, Exception) as exc:
            log.warning(
                "[%s] transient failure (attempt %d/%d): %s",
                self.name,
                job.attempts + 1,
                self.settings.max_retries,
                exc,
            )
            self.queue.fail(job, str(exc))
        else:
            self.queue.ack(job)
            log.info(
                "[%s] ok job=%s in %.2fs",
                self.name,
                job.id,
                time.time() - started,
            )

    def _maybe_promote(self) -> None:
        now = time.time()
        if now - self._last_promote < 1.0:
            return
        self._last_promote = now
        self.queue.promote_due(now)

    def _stop(self, *_: Any) -> None:
        log.info("[%s] received shutdown signal", self.name)
        self._running = False
