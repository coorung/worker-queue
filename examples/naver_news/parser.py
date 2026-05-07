"""HTML parser for a Naver news article page.

This is intentionally defensive: Naver changes its DOM frequently, so we
look up several selectors and fall back to OpenGraph meta tags. If you see
parsing failures in the logs, update the SELECTORS lists below.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from bs4 import BeautifulSoup


TITLE_SELECTORS = [
    "h2#title_area span",
    "h2.media_end_head_headline",
    "h3#articleTitle",
]
CONTENT_SELECTORS = [
    "article#dic_area",
    "div#newsct_article",
    "div#articleBodyContents",
]
PUBLISHER_SELECTORS = [
    "a.media_end_head_top_logo img",
    "meta[property='og:article:author']",
]
DATETIME_SELECTORS = [
    "span.media_end_head_info_datestamp_time",
    "span._ARTICLE_DATE_TIME",
]
AUTHOR_SELECTORS = [
    "em.media_end_head_journalist_name",
    "span.byline_s",
]
SECTION_SELECTORS = [
    "em.media_end_categorize_item",
    "a.Nlist_item._LNB_ITEM.is_active span.Nitem_link_menu",
]


@dataclass
class ParsedArticle:
    url: str
    title: str
    content: str
    publisher: Optional[str]
    author: Optional[str]
    section: Optional[str]
    published_at: Optional[datetime]
    raw_html_size: int


def _first_text(soup: BeautifulSoup, selectors: list[str]) -> Optional[str]:
    for sel in selectors:
        node = soup.select_one(sel)
        if not node:
            continue
        if node.name == "meta":
            value = node.get("content")
        elif node.name == "img":
            value = node.get("alt")
        else:
            value = node.get_text(" ", strip=True)
        if value:
            return value.strip()
    return None


def _parse_datetime(soup: BeautifulSoup) -> Optional[datetime]:
    for sel in DATETIME_SELECTORS:
        node = soup.select_one(sel)
        if not node:
            continue
        # Naver puts the parseable timestamp in `data-date-time` like
        # "2026-05-07 09:31:00".
        raw = node.get("data-date-time") or node.get("data-modify-date-time")
        if raw:
            try:
                return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        text = node.get_text(strip=True)
        for fmt in ("%Y.%m.%d. %p %I:%M", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    og_time = soup.select_one("meta[property='article:published_time']")
    if og_time and og_time.get("content"):
        try:
            return datetime.fromisoformat(og_time["content"].replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def parse_article(url: str, html: str) -> ParsedArticle:
    soup = BeautifulSoup(html, "lxml")

    title = _first_text(soup, TITLE_SELECTORS) or _og(soup, "og:title") or ""
    content_node = None
    for sel in CONTENT_SELECTORS:
        content_node = soup.select_one(sel)
        if content_node:
            break
    content = content_node.get_text("\n", strip=True) if content_node else ""

    publisher = _first_text(soup, PUBLISHER_SELECTORS) or _og(soup, "og:site_name")
    author = _first_text(soup, AUTHOR_SELECTORS)
    section = _first_text(soup, SECTION_SELECTORS)
    published_at = _parse_datetime(soup)

    return ParsedArticle(
        url=url,
        title=title,
        content=content,
        publisher=publisher,
        author=author,
        section=section,
        published_at=published_at,
        raw_html_size=len(html),
    )


def _og(soup: BeautifulSoup, prop: str) -> Optional[str]:
    node = soup.select_one(f"meta[property='{prop}']")
    if node and node.get("content"):
        return node["content"].strip()
    return None
