"""arXiv daily announcements via rss.arxiv.org (one feed per day per category set).

The listing itself is a weak signal -- every paper appears here -- but it gives every paper an
authoritative title/abstract/authors record that newsletter mentions attach to.
"""

import re
from collections.abc import Iterable
from datetime import datetime

from dl.adapters._feeds import entry_datetime, fetch_feed
from dl.adapters.base import ItemCandidate, RawDoc, SourceAdapter, register
from dl.extract.ids import arxiv_url, classify_url, normalize_arxiv_id

FEED_URL = "https://rss.arxiv.org/rss/{cats}"
DEFAULT_CATEGORIES = ["cs.LG", "cs.CL", "cs.AI", "cs.CV", "stat.ML"]
DEFAULT_ANNOUNCE_TYPES = ["new", "cross"]

_DESC_RE = re.compile(
    r"^arXiv:(?P<id>\S+?)(?:v(?P<ver>\d+))?\s+Announce Type:\s*(?P<type>[\w-]+)\s*"
    r"(?:Abstract:\s*)?(?P<abstract>.*)$",
    re.DOTALL,
)
# Abstracts often end with "Code is available at https://github.com/..."
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"')\]]+")


def parse_description(desc: str) -> dict:
    m = _DESC_RE.match((desc or "").strip())
    if not m:
        return {"abstract": (desc or "").strip()}
    return {
        "arxiv_id": m.group("id"),
        "version": int(m.group("ver") or 1),
        "announce_type": m.group("type"),
        "abstract": " ".join(m.group("abstract").split()),
    }


def split_authors(raw: str) -> list[str]:
    return [a.strip() for a in re.split(r",\s*|\s+and\s+", raw or "") if a.strip()]


@register("arxiv")
class ArxivAdapter(SourceAdapter):
    """Options: categories (list), announce_types (new | cross | replace | replace-cross)."""

    def fetch(self, since: datetime | None) -> Iterable[RawDoc]:
        cats = self.options.get("categories", DEFAULT_CATEGORIES)
        wanted = set(self.options.get("announce_types", DEFAULT_ANNOUNCE_TYPES))
        feed = fetch_feed(self.http, FEED_URL.format(cats="+".join(cats)))
        for entry in feed.entries:
            info = parse_description(entry.get("summary", ""))
            announce = entry.get("arxiv_announce_type") or info.get("announce_type")
            if announce not in wanted:
                continue
            aid = normalize_arxiv_id(info.get("arxiv_id", "")) or normalize_arxiv_id(
                entry.get("link", "").rsplit("/", 1)[-1]
            )
            if not aid:
                continue
            version = info.get("version", 1)
            yield RawDoc(
                external_id=f"{aid}v{version}",
                url=arxiv_url(aid),
                title=" ".join((entry.get("title") or "").split()) or None,
                published_at=entry_datetime(entry),
                content_text=info.get("abstract"),
                payload={
                    "arxiv_id": aid,
                    "version": version,
                    "announce_type": announce,
                    "authors": split_authors(entry.get("author", "")),
                    "categories": [t["term"] for t in entry.get("tags", []) if t.get("term")],
                    "license": entry.get("rights"),
                },
            )

    def extract(self, raw: RawDoc) -> list[ItemCandidate]:
        p = raw.payload
        aid = p["arxiv_id"]
        paper = ItemCandidate(
            canonical_id=f"arxiv:{aid}",
            kind="paper",
            url=arxiv_url(aid),
            role="self",
            authoritative=True,
            title=raw.title,
            summary=raw.content_text,
            authors=p.get("authors", []),
            published_at=raw.published_at,
            meta={
                "arxiv_categories": p.get("categories", []),
                "arxiv_primary_category": (p.get("categories") or [None])[0],
                "arxiv_license": p.get("license"),
            },
        )
        out = [paper]
        for url in _URL_IN_TEXT_RE.findall(raw.content_text or ""):
            ref = classify_url(url.rstrip(".,;:"))
            if ref and ref.kind == "repo" and all(c.canonical_id != ref.canonical_id for c in out):
                out.append(ItemCandidate(ref.canonical_id, ref.kind, ref.url, mention=False))
                paper.links.append(("code", ref.canonical_id))
        return out
