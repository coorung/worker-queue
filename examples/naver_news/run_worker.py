"""Naver news worker.

For each job (a single article URL), fetch -> parse -> UPSERT into PostgreSQL.
Runs as a daemon and keeps both the HTTP session and PG connection pool open
for its entire lifetime.

Run locally:
    PYTHONPATH=. python examples/naver_news/run_worker.py
"""
from __future__ import annotations

import logging
from typing import Any

import requests

from template.pg import PgWriter
from template.worker import BaseWorker, PermanentError, TransientError

from examples.naver_news.parser import parse_article


log = logging.getLogger(__name__)


UPSERT_SQL = """
INSERT INTO news_articles
    (url, source, section, title, publisher, author, published_at,
     content, raw_html_size, collected_at, updated_at)
VALUES
    (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
ON CONFLICT (url) DO UPDATE SET
    title         = EXCLUDED.title,
    publisher     = EXCLUDED.publisher,
    author        = EXCLUDED.author,
    section       = COALESCE(EXCLUDED.section, news_articles.section),
    published_at  = COALESCE(EXCLUDED.published_at, news_articles.published_at),
    content       = EXCLUDED.content,
    raw_html_size = EXCLUDED.raw_html_size,
    updated_at    = NOW();
"""


class NaverNewsWorker(BaseWorker):
    name = "naver_news_worker"

    def on_start(self) -> None:
        self.pg = PgWriter()
        log.info("[%s] postgres pool ready", self.name)

    def on_stop(self) -> None:
        if hasattr(self, "pg"):
            self.pg.close()

    def process(self, payload: dict[str, Any]) -> None:
        url = payload.get("url")
        if not url:
            raise PermanentError("missing url in payload")

        try:
            response = self.http.get(url)
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (404, 410):
                raise PermanentError(f"article gone: {status}") from exc
            raise TransientError(f"http {status}") from exc
        except requests.RequestException as exc:
            raise TransientError(f"network: {exc}") from exc

        article = parse_article(url, response.text)
        if not article.title or not article.content:
            raise PermanentError("parser returned empty title/content")

        self.pg.execute(
            UPSERT_SQL,
            (
                article.url,
                "naver_news",
                payload.get("section") or article.section,
                article.title,
                article.publisher,
                article.author,
                article.published_at,
                article.content,
                article.raw_html_size,
            ),
        )
        log.info("[%s] saved url=%s title=%r", self.name, article.url, article.title[:60])


if __name__ == "__main__":
    NaverNewsWorker.from_env().run()
