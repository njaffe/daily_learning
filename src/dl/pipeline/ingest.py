"""Fetch sources into raw_documents, then process pending documents into items and mentions."""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from dl.adapters import RawDoc, SourceAdapter, get_adapter
from dl.config import SourceConfig, load_sources
from dl.db import session_scope
from dl.db.models import RawDocument, Source
from dl.pipeline.resolve import apply_candidates
from dl.settings import get_settings

log = logging.getLogger(__name__)


@dataclass
class SourceResult:
    key: str
    new: int = 0
    updated: int = 0
    unchanged: int = 0
    processed: int = 0
    mentions: int = 0
    error: str | None = None


@dataclass
class RunResult:
    sources: list[SourceResult] = field(default_factory=list)


def make_http_client() -> httpx.Client:
    s = get_settings()
    return httpx.Client(
        headers={"User-Agent": s.user_agent},
        timeout=s.http_timeout_seconds,
        follow_redirects=True,
    )


def sync_sources(session: Session, configs: list[SourceConfig]) -> dict[str, Source]:
    """Mirror sources.yaml into the sources table. Sources removed from the file are disabled,
    not deleted, so their history stays."""
    existing = {s.key: s for s in session.scalars(select(Source))}
    for cfg in configs:
        row = existing.get(cfg.key)
        if row is None:
            row = Source(key=cfg.key)
            session.add(row)
            existing[cfg.key] = row
        row.name, row.adapter, row.kind = cfg.name, cfg.adapter, cfg.kind
        row.trust, row.enabled, row.options = cfg.trust, cfg.enabled, cfg.options
    configured = {c.key for c in configs}
    for key, row in existing.items():
        if key not in configured:
            row.enabled = False
    session.flush()
    return existing


def store_documents(session: Session, source: Source, docs: list[RawDoc], res: SourceResult):
    known = {
        r.external_id: r
        for r in session.scalars(
            select(RawDocument).where(
                RawDocument.source_id == source.id,
                RawDocument.external_id.in_([d.external_id for d in docs]),
            )
        )
    }
    for doc in docs:
        h = doc.content_hash()
        row = known.get(doc.external_id)
        if row is not None and row.content_hash == h:
            res.unchanged += 1
            continue
        if row is None:
            row = RawDocument(source_id=source.id, external_id=doc.external_id)
            session.add(row)
            known[doc.external_id] = row
            res.new += 1
        else:
            res.updated += 1
        row.url, row.title, row.published_at = doc.url, doc.title, doc.published_at
        row.content_html, row.content_text = doc.content_html, doc.content_text
        row.payload, row.content_hash = doc.payload, h
        row.processed_at = None
    session.flush()


def to_raw_doc(row: RawDocument) -> RawDoc:
    return RawDoc(
        external_id=row.external_id,
        url=row.url,
        title=row.title,
        published_at=row.published_at,
        content_html=row.content_html,
        content_text=row.content_text,
        payload=row.payload or {},
    )


def process_pending(
    session: Session, source: Source, adapter: SourceAdapter, res: SourceResult, *, everything=False
):
    stmt = select(RawDocument).where(RawDocument.source_id == source.id)
    if not everything:
        stmt = stmt.where(RawDocument.processed_at.is_(None))
    for row in session.scalars(stmt.order_by(RawDocument.id)).all():
        candidates = adapter.extract(to_raw_doc(row))
        res.mentions += apply_candidates(session, row, candidates)
        row.processed_at = datetime.now(UTC)
        res.processed += 1


def run(
    only: list[str] | None = None,
    *,
    fetch: bool = True,
    process: bool = True,
    reprocess: bool = False,
) -> RunResult:
    """Fetch and/or process every enabled source (or just `only`). Each source commits in its
    own transaction so one broken feed doesn't roll back the others."""
    configs = {c.key: c for c in load_sources(get_settings().sources_path)}
    if only:
        unknown = set(only) - set(configs)
        if unknown:
            raise ValueError(f"unknown source keys: {sorted(unknown)}")
    with session_scope() as session:
        sync_sources(session, list(configs.values()))

    result = RunResult()
    with make_http_client() as http:
        for key, cfg in configs.items():
            if (only and key not in only) or (not only and not cfg.enabled):
                continue
            res = SourceResult(key=key)
            result.sources.append(res)
            adapter = get_adapter(cfg, http)
            try:
                with session_scope() as session:
                    source = session.scalar(select(Source).where(Source.key == key))
                    if fetch:
                        docs = list(adapter.fetch(source.last_fetched_at))
                        store_documents(session, source, docs, res)
                        source.last_fetched_at = datetime.now(UTC)
                        source.last_error = None
                    if process:
                        process_pending(session, source, adapter, res, everything=reprocess)
            except Exception as exc:  # noqa: BLE001 -- record and move on to the next source
                log.exception("source %s failed", key)
                res.error = f"{type(exc).__name__}: {exc}"
                with session_scope() as session:
                    source = session.scalar(select(Source).where(Source.key == key))
                    source.last_error = res.error[:2000]
    return result
