"""Entity resolution: apply a document's ItemCandidates to the items/mentions/links tables."""

from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from dl.adapters.base import ItemCandidate
from dl.db.models import Item, ItemLink, Mention, RawDocument


def upsert_item(session: Session, cand: ItemCandidate) -> Item:
    item = session.scalar(select(Item).where(Item.canonical_id == cand.canonical_id))
    if item is None:
        item = Item(
            canonical_id=cand.canonical_id,
            kind=cand.kind,
            url=cand.url,
            title=cand.title,
            summary=cand.summary if cand.authoritative else None,
            authors=cand.authors,
            published_at=cand.published_at,
            meta=dict(cand.meta),
            authoritative=cand.authoritative,
        )
        session.add(item)
        session.flush()
        return item

    if cand.authoritative:
        item.title = cand.title or item.title
        item.summary = cand.summary or item.summary
        item.authors = cand.authors or item.authors
        item.published_at = cand.published_at or item.published_at
        item.url = cand.url or item.url
        item.authoritative = True
    elif not item.authoritative:
        # Anchor text from a newsletter: keep the first, it's as good as any later one.
        item.title = item.title or cand.title
        item.url = item.url or cand.url
    if cand.meta:
        item.meta = {**item.meta, **cand.meta}  # reassign so SQLAlchemy sees the JSONB change
    item.updated_at = datetime.now(UTC)
    return item


def apply_candidates(session: Session, raw: RawDocument, candidates: list[ItemCandidate]) -> int:
    """Upsert items, replace this document's mentions, add links. Returns mention count."""
    by_cid: dict[str, Item] = {}
    for cand in candidates:
        by_cid[cand.canonical_id] = upsert_item(session, cand)

    # Reprocessing a document replaces its mentions wholesale.
    session.execute(delete(Mention).where(Mention.raw_document_id == raw.id))
    mentioned_at = raw.published_at or raw.fetched_at
    n_mentions = 0
    seen_items: set[int] = set()
    for cand in candidates:
        item = by_cid[cand.canonical_id]
        if cand.mention and item.id not in seen_items:
            seen_items.add(item.id)
            session.add(
                Mention(
                    item_id=item.id,
                    raw_document_id=raw.id,
                    source_id=raw.source_id,
                    role=cand.role,
                    anchor_text=cand.anchor_text,
                    context=cand.context,
                    mentioned_at=mentioned_at,
                )
            )
            n_mentions += 1
        for relation, target_cid in cand.links:
            target = by_cid.get(target_cid)
            if target is None or target.id == item.id:
                continue
            session.execute(
                pg_insert(ItemLink)
                .values(
                    from_item_id=item.id,
                    to_item_id=target.id,
                    relation=relation,
                    source_id=raw.source_id,
                )
                .on_conflict_do_nothing()
            )
    return n_mentions
