"""Generic RSS/Atom adapter for newsletters (Substack, Beehiiv, Buttondown, ...) and blogs."""

import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from dl.adapters._feeds import entry_authors, entry_datetime, entry_html, fetch_feed
from dl.adapters.base import ItemCandidate, RawDoc, SourceAdapter, register
from dl.extract.ids import CanonicalRef, arxiv_url, classify_url, find_arxiv_ids_in_text
from dl.extract.links import extract_links, html_to_text, is_descriptive_anchor

SUMMARY_MAX_CHARS = 1200
DEFAULT_MAX_AGE_DAYS = 14


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _host(url: str | None) -> str:
    return (urlsplit(url or "").hostname or "").lower().removeprefix("www.")


@register("rss")
class RSSAdapter(SourceAdapter):
    """Options: url, self_item (default true), self_item_skip_title (regex: posts whose title
    matches are link digests, not feed items), extract_links (default: kind == newsletter),
    max_age_days (default 14), keep_own_links (default false)."""

    def fetch(self, since: datetime | None) -> Iterable[RawDoc]:
        # Feeds only expose their latest N entries and sometimes backdate them, so we ignore
        # `since` and let content-hash dedup in the ingest step skip what we already have.
        max_age = timedelta(days=self.options.get("max_age_days", DEFAULT_MAX_AGE_DAYS))
        cutoff = datetime.now(UTC) - max_age
        feed = fetch_feed(self.http, self.options["url"])
        for entry in feed.entries:
            published = entry_datetime(entry)
            if published and published < cutoff:
                continue
            link = entry.get("link")
            external_id = entry.get("id") or link
            if not external_id:
                continue
            yield RawDoc(
                external_id=external_id,
                url=link,
                title=(entry.get("title") or "").strip() or None,
                published_at=published,
                content_html=entry_html(entry),
                payload={
                    "authors": entry_authors(entry),
                    "tags": [t.get("term") for t in entry.get("tags", []) if t.get("term")],
                    "description": entry.get("summary", ""),
                },
            )

    def extract(self, raw: RawDoc) -> list[ItemCandidate]:
        opts = self.options
        self_item = opts.get("self_item", True)
        skip_title = opts.get("self_item_skip_title")
        if self_item and skip_title and re.search(skip_title, raw.title or ""):
            self_item = False
        do_links = opts.get("extract_links", self.config.kind == "newsletter")
        html = raw.content_html or ""
        text = html_to_text(html)

        candidates: dict[str, ItemCandidate] = {}
        self_ref = classify_url(raw.url) if raw.url else None

        if self_item and self_ref:
            description = html_to_text(raw.payload.get("description", "")) or text
            candidates[self_ref.canonical_id] = ItemCandidate(
                canonical_id=self_ref.canonical_id,
                kind=self_ref.kind,
                url=self_ref.url,
                role="self",
                authoritative=True,
                title=raw.title,
                summary=_truncate(description, SUMMARY_MAX_CHARS) if description else None,
                authors=raw.payload.get("authors", []),
                published_at=raw.published_at,
                meta={"tags": raw.payload.get("tags", [])} if raw.payload.get("tags") else {},
            )

        if do_links:
            skip_hosts = set() if opts.get("keep_own_links") else {_host(raw.url)} - {""}
            for link in extract_links(html, skip_hosts=skip_hosts):
                ref = classify_url(link.url)
                if ref is None or (self_ref and ref.canonical_id == self_ref.canonical_id):
                    continue
                self._add_link(candidates, ref, link.anchor_text, link.context)

            # Papers cited as "arXiv:2610.31678" in prose, without a link.
            for aid in find_arxiv_ids_in_text(text):
                ref = CanonicalRef(f"arxiv:{aid}", "paper", arxiv_url(aid))
                self._add_link(candidates, ref, None, _window(text, aid))

        return list(candidates.values())

    @staticmethod
    def _add_link(
        candidates: dict[str, ItemCandidate], ref: CanonicalRef, anchor: str | None, context: str
    ) -> None:
        if ref.canonical_id in candidates:
            return
        candidates[ref.canonical_id] = ItemCandidate(
            canonical_id=ref.canonical_id,
            kind=ref.kind,
            url=ref.url,
            role="link",
            title=provisional_title(ref, anchor),
            anchor_text=anchor or None,
            context=context or None,
        )


def provisional_title(ref: CanonicalRef, anchor: str | None) -> str | None:
    """Best title we can give a linked item before an authoritative source describes it."""
    if ref.kind in ("repo", "model", "dataset", "space"):
        return ref.canonical_id.split(":", 1)[1]  # owner/name says more than "GitHub repo"
    if ref.kind == "tweet":
        # Anchors on tweet links are arbitrary phrases; the handle is at least accurate.
        return "@" + urlsplit(ref.url).path.split("/")[1]
    return anchor if is_descriptive_anchor(anchor) else None


def _window(text: str, needle: str, radius: int = 250) -> str:
    m = re.search(re.escape(needle), text)
    if not m:
        return ""
    start, end = max(0, m.start() - radius), min(len(text), m.end() + radius)
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")
