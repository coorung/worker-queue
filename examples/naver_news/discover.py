"""Discover new Naver news article URLs from RSS / listing pages.

We pull from a couple of sources and merge them:
  1. RSS feeds (one per section)
  2. (Optional) "최신 뉴스" listing HTML page

The output is a list of dicts: {"url": ..., "section": ...}.

Naver occasionally changes feed paths -- if you see empty results, verify
the URL in a browser and update FEEDS below.
"""
from __future__ import annotations

import logging
from typing import Iterable
from xml.etree import ElementTree as ET

from template.http_client import HttpSession


log = logging.getLogger(__name__)


# Section -> RSS url. Update if Naver moves the endpoints.
FEEDS: dict[str, str] = {
    "politics": "https://rss.naver.com/section/politics.xml",
    "economy": "https://rss.naver.com/section/economy.xml",
    "society": "https://rss.naver.com/section/society.xml",
    "world": "https://rss.naver.com/section/world.xml",
    "it": "https://rss.naver.com/section/it.xml",
}


def _parse_rss(xml_text: str, section: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        log.warning("RSS parse error in %s: %s", section, exc)
        return items
    for item in root.iter("item"):
        link = item.findtext("link")
        if not link:
            continue
        items.append({"url": link.strip(), "section": section})
    return items


def discover_urls(http: HttpSession) -> Iterable[dict[str, str]]:
    """Yield {"url", "section"} dicts for every article seen across feeds."""
    for section, feed_url in FEEDS.items():
        try:
            resp = http.get(feed_url, headers={"Accept": "application/rss+xml,application/xml"})
        except Exception as exc:
            log.warning("failed to fetch %s: %s", feed_url, exc)
            continue
        for entry in _parse_rss(resp.text, section):
            yield entry
