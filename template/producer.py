"""BaseProducer: high-frequency poller that publishes new work to Redis.

Subclass it and implement `discover()`. The base class handles:
  - polling on a jittered interval
  - 1st-pass dedup against Redis (so we don't re-enqueue the same URL)
  - graceful shutdown on SIGINT/SIGTERM
  - basic logging

Typical use:

    class MyProducer(BaseProducer):
        def discover(self):
            for url in fetch_listing():
                yield {"url": url}

    if __name__ == "__main__":
        MyProducer.from_env().run()
"""
from __future__ import annotations

import logging
import random
import signal
import time
from typing import Any, Iterable

from .config import Settings
from .dedup import Deduper
from .queue_client import RedisQueue


log = logging.getLogger(__name__)


class BaseProducer:
    #: Override in subclasses. Used as a logger/metric tag.
    name: str = "producer"

    #: The dedup key on each payload. Defaults to "url".
    dedup_field: str = "url"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.queue = RedisQueue(
            redis_url=settings.redis_url,
            queue_name=settings.queue_name,
            max_retries=settings.max_retries,
            retry_backoff_seconds=settings.retry_backoff_seconds,
        )
        self.dedup = Deduper(
            redis_url=settings.redis_url,
            namespace=settings.dedup_key,
            ttl_seconds=settings.dedup_ttl_seconds,
        )
        self._running = True

    @classmethod
    def from_env(cls) -> "BaseProducer":
        return cls(Settings.load())

    # --- override me ----------------------------------------------------
    def discover(self) -> Iterable[dict[str, Any]]:
        """Yield candidate payloads. Each must contain `dedup_field`.

        The base loop calls this once per tick.
        """
        raise NotImplementedError

    # --- main loop ------------------------------------------------------
    def run(self) -> None:
        logging.basicConfig(
            level=self.settings.log_level,
            format="%(asctime)s [%(levelname)s] %(name)s :: %(message)s",
        )
        signal.signal(signal.SIGINT, self._stop)
        signal.signal(signal.SIGTERM, self._stop)
        log.info("[%s] producer starting", self.name)

        while self._running:
            tick_started = time.time()
            try:
                self._tick()
            except Exception:
                log.exception("[%s] tick failed", self.name)

            sleep_for = self.settings.poll_interval_seconds + random.uniform(
                0, self.settings.poll_jitter_seconds
            )
            elapsed = time.time() - tick_started
            remaining = max(0.0, sleep_for - elapsed)
            self._sleep(remaining)

        log.info("[%s] producer stopped", self.name)

    def _tick(self) -> None:
        candidates = list(self.discover())
        if not candidates:
            return

        new_count = 0
        for payload in candidates:
            key = payload.get(self.dedup_field)
            if not key:
                log.warning("[%s] payload missing %r: %r", self.name, self.dedup_field, payload)
                continue
            if not self.dedup.mark(key):
                continue
            self.queue.enqueue(payload)
            new_count += 1

        log.info(
            "[%s] tick: %d candidates, %d new -> queue size=%d",
            self.name,
            len(candidates),
            new_count,
            self.queue.size(),
        )

    def _sleep(self, seconds: float) -> None:
        end = time.time() + seconds
        while self._running and time.time() < end:
            time.sleep(min(0.5, end - time.time()))

    def _stop(self, *_: Any) -> None:
        log.info("[%s] received shutdown signal", self.name)
        self._running = False
