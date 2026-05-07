"""URL/key-level deduplication using Redis.

We use a SET with per-key TTL implemented via a parallel hash of timestamps,
or -- simpler and good enough for most cases -- `SET key value NX EX ttl`,
where the key is namespaced and the value is a marker.

For very large key spaces (10M+ URLs) consider RedisBloom (`BF.ADD`).
This module exposes a swappable interface so you can change the backend
without touching producers or workers.
"""
from __future__ import annotations

import hashlib
from typing import Iterable

import redis


def _fingerprint(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


class Deduper:
    def __init__(self, redis_url: str, namespace: str, ttl_seconds: int) -> None:
        self.r = redis.Redis.from_url(redis_url, decode_responses=True)
        self.namespace = namespace
        self.ttl = ttl_seconds

    def _k(self, key: str) -> str:
        return f"{self.namespace}:{_fingerprint(key)}"

    def seen(self, key: str) -> bool:
        return bool(self.r.exists(self._k(key)))

    def mark(self, key: str) -> bool:
        """Atomically mark `key` as seen.

        Returns True if this is the first time we've seen it (i.e. caller
        should proceed), False if it was already seen (skip).
        """
        ok = self.r.set(self._k(key), "1", nx=True, ex=self.ttl)
        return bool(ok)

    def mark_many(self, keys: Iterable[str]) -> list[str]:
        """Returns the subset of keys that were newly marked."""
        new_keys: list[str] = []
        pipe = self.r.pipeline()
        keys = list(keys)
        for key in keys:
            pipe.set(self._k(key), "1", nx=True, ex=self.ttl)
        results = pipe.execute()
        for key, ok in zip(keys, results):
            if ok:
                new_keys.append(key)
        return new_keys
