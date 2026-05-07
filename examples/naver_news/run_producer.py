"""Naver news producer.

Polls RSS feeds every ~35-45s and enqueues new article URLs.

Run locally:
    PYTHONPATH=. python examples/naver_news/run_producer.py
"""
from __future__ import annotations

from typing import Iterable

from template.http_client import HttpSession
from template.producer import BaseProducer

from examples.naver_news.discover import discover_urls


class NaverNewsProducer(BaseProducer):
    name = "naver_news_producer"
    dedup_field = "url"

    def __init__(self, settings) -> None:
        super().__init__(settings)
        # Re-use one Keep-Alive session across ticks; never re-create per call.
        self.http = HttpSession(
            min_delay=settings.request_min_delay,
            max_delay=settings.request_max_delay,
            timeout=settings.request_timeout,
        )

    def discover(self) -> Iterable[dict]:
        yield from discover_urls(self.http)


if __name__ == "__main__":
    NaverNewsProducer.from_env().run()
