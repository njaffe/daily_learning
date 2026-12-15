"""The SourceAdapter contract.

An adapter does two things, kept separate so stored documents can be reprocessed when
extraction logic improves without refetching:

    fetch(since)   -> RawDoc[]        network: get new documents from the source
    extract(raw)   -> ItemCandidate[] pure: what items does this document describe or mention?

Adding a source (IMAP newsletters, Hacker News, Bluesky, X API, an X scraper, ...) means
writing one subclass and registering it with @register("name").
"""

import hashlib
import json
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

import httpx

from dl.config import SourceConfig


@dataclass
class RawDoc:
    external_id: str
    url: str | None = None
    title: str | None = None
    published_at: datetime | None = None
    content_html: str | None = None
    content_text: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def content_hash(self) -> str:
        blob = json.dumps(
            [self.url, self.title, self.content_html, self.content_text, self.payload],
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(blob.encode()).hexdigest()


@dataclass
class ItemCandidate:
    canonical_id: str
    kind: str
    url: str | None
    # "self" = the document is this item; "link" = the document points at it.
    role: str = "link"
    # Authoritative candidates (the item's own feed entry, arXiv, HF) overwrite title/summary;
    # non-authoritative ones (a newsletter's anchor text) only fill blanks.
    authoritative: bool = False
    title: str | None = None
    summary: str | None = None
    authors: list[str] = field(default_factory=list)
    published_at: datetime | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    anchor_text: str | None = None
    context: str | None = None
    # (relation, canonical_id) edges to other candidates from the same document,
    # e.g. ("code", "github:owner/repo").
    links: list[tuple[str, str]] = field(default_factory=list)
    # Record a mention for this candidate. False for items that exist only as link targets
    # (a repo named in HF metadata isn't something HF "mentioned" editorially).
    mention: bool = True


class SourceAdapter(ABC):
    name: ClassVar[str]

    def __init__(self, config: SourceConfig, http: httpx.Client):
        self.config = config
        self.http = http

    @property
    def options(self) -> dict[str, Any]:
        return self.config.options

    @abstractmethod
    def fetch(self, since: datetime | None) -> Iterable[RawDoc]:
        """Yield documents published after `since` (None = adapter's default window)."""

    @abstractmethod
    def extract(self, raw: RawDoc) -> list[ItemCandidate]:
        """Turn a stored document into item candidates. Must not touch the network."""


ADAPTERS: dict[str, type[SourceAdapter]] = {}


def register(name: str):
    def deco(cls: type[SourceAdapter]) -> type[SourceAdapter]:
        cls.name = name
        ADAPTERS[name] = cls
        return cls

    return deco


def get_adapter(config: SourceConfig, http: httpx.Client) -> SourceAdapter:
    try:
        cls = ADAPTERS[config.adapter]
    except KeyError:
        raise ValueError(
            f"source {config.key!r}: unknown adapter {config.adapter!r} (known: {sorted(ADAPTERS)})"
        ) from None
    return cls(config, http)
