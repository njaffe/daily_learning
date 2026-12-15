"""Helpers shared by feed-based adapters."""

import calendar
from datetime import UTC, datetime
from typing import Any

import feedparser
import httpx


def fetch_feed(http: httpx.Client, url: str) -> feedparser.FeedParserDict:
    resp = http.get(url, follow_redirects=True)
    resp.raise_for_status()
    feed = feedparser.parse(resp.content)
    if feed.bozo and not feed.entries:
        raise ValueError(f"unparseable feed at {url}: {feed.bozo_exception!r}")
    return feed


def entry_datetime(entry: Any) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        st = entry.get(key)
        if st:
            return datetime.fromtimestamp(calendar.timegm(st), tz=UTC)
    return None


def entry_authors(entry: Any) -> list[str]:
    names = [a.get("name", "").strip() for a in entry.get("authors", []) if a.get("name")]
    return [n for n in names if n]


def entry_html(entry: Any) -> str:
    """Full content when the feed carries it, else the summary/description."""
    content = entry.get("content") or []
    html_parts = [c.get("value", "") for c in content if "html" in (c.get("type") or "html")]
    if html_parts:
        return max(html_parts, key=len)
    return entry.get("summary", "") or ""
