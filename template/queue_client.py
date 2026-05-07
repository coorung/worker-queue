"""Redis-backed work queue with retries and an in-flight (processing) list.

Design:
- `LPUSH` to enqueue, `BRPOPLPUSH` to atomically reserve a job onto the
  per-worker processing list, so a crash never loses the job.
- On success, the worker `LREM`s the job from the processing list.
- On failure, the worker decrements `attempts` and either re-enqueues with
  exponential backoff (via a delayed sorted set) or moves it to a dead
  letter queue.
- A separate "scheduler" call promotes due delayed jobs back into the main
  queue. The Worker calls this periodically.

This is intentionally small and dependency-light. For heavy production use
you may prefer `rq`, `arq`, or `celery` -- this file shows the moving parts
so juniors understand what those libraries do under the hood.
"""
from __future__ import annotations

import json
import socket
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

import redis


@dataclass
class Job:
    payload: dict[str, Any]
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    attempts: int = 0
    enqueued_at: float = field(default_factory=time.time)

    def to_json(self) -> str:
        return json.dumps(
            {
                "id": self.id,
                "payload": self.payload,
                "attempts": self.attempts,
                "enqueued_at": self.enqueued_at,
            },
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, raw: str) -> "Job":
        data = json.loads(raw)
        return cls(
            id=data["id"],
            payload=data["payload"],
            attempts=data.get("attempts", 0),
            enqueued_at=data.get("enqueued_at", time.time()),
        )


class RedisQueue:
    def __init__(
        self,
        redis_url: str,
        queue_name: str,
        max_retries: int = 3,
        retry_backoff_seconds: float = 5.0,
        worker_id: Optional[str] = None,
    ) -> None:
        self.r = redis.Redis.from_url(redis_url, decode_responses=True)
        self.queue = queue_name
        self.delayed = f"{queue_name}:delayed"
        self.dead = f"{queue_name}:dead"
        self.max_retries = max_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self.worker_id = worker_id or f"{socket.gethostname()}:{uuid.uuid4().hex[:8]}"
        self.processing = f"{queue_name}:processing:{self.worker_id}"

    # --- producer side -------------------------------------------------
    def enqueue(self, payload: dict[str, Any]) -> Job:
        job = Job(payload=payload)
        self.r.lpush(self.queue, job.to_json())
        return job

    def size(self) -> int:
        return int(self.r.llen(self.queue))

    # --- worker side ---------------------------------------------------
    def reserve(self, timeout: int = 5) -> Optional[Job]:
        """Block up to `timeout` seconds waiting for a job, atomically
        moving it to this worker's processing list.
        """
        raw = self.r.brpoplpush(self.queue, self.processing, timeout=timeout)
        if raw is None:
            return None
        return Job.from_json(raw)

    def ack(self, job: Job) -> None:
        """Mark a job as completed (remove from processing list)."""
        self.r.lrem(self.processing, 1, job.to_json())

    def fail(self, job: Job, error: str) -> None:
        """Handle a failed job: schedule retry with backoff or DLQ."""
        raw = job.to_json()
        self.r.lrem(self.processing, 1, raw)

        job.attempts += 1
        if job.attempts >= self.max_retries:
            self.r.lpush(
                self.dead,
                json.dumps(
                    {"job": json.loads(job.to_json()), "error": error, "failed_at": time.time()},
                    ensure_ascii=False,
                ),
            )
            return

        delay = self.retry_backoff_seconds * (2 ** (job.attempts - 1))
        run_at = time.time() + delay
        self.r.zadd(self.delayed, {job.to_json(): run_at})

    # --- scheduler -----------------------------------------------------
    def promote_due(self, now: Optional[float] = None) -> int:
        """Move delayed jobs whose run_at <= now back into the main queue.
        Returns the number promoted. Safe to call from any worker.
        """
        now = now if now is not None else time.time()
        promoted = 0
        while True:
            items = self.r.zrangebyscore(self.delayed, 0, now, start=0, num=20)
            if not items:
                break
            for raw in items:
                removed = self.r.zrem(self.delayed, raw)
                if removed:
                    self.r.lpush(self.queue, raw)
                    promoted += 1
        return promoted

    def recover_orphans(self, max_age_seconds: int) -> int:
        """If a worker crashes, its processing list may hold abandoned jobs.
        On startup, a worker can call this against its own processing list
        to re-enqueue anything left behind.
        """
        recovered = 0
        while True:
            raw = self.r.rpoplpush(self.processing, self.queue)
            if raw is None:
                break
            recovered += 1
        return recovered
