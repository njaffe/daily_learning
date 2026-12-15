"""Read-side queries for the web UI.

Phase 1 ranks by simple, explainable signals (distinct sources, HF upvotes, recency).
Phase 3 replaces `sort="signal"` with the weighted score from the plan.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import Float, and_, cast, desc, distinct, exists, func, or_, select
from sqlalchemy.orm import Session

from dl.db.models import Item, ItemLink, Mention, RawDocument, Source

Sort = Literal["signal", "recent", "upvotes", "relevance"]
PAGE_SIZE = 50


@dataclass
class FeedFilters:
    q: str = ""
    kind: str = ""
    source: str = ""
    days: int = 3
    min_sources: int = 1
    has_code: bool = False
    hide_arxiv_only: bool = True
    sort: Sort = "signal"
    offset: int = 0


@dataclass
class FeedRow:
    item: Item
    n_sources: int
    n_mentions: int
    last_seen: datetime | None
    source_names: list[str]
    has_code: bool
    blurbs: list[tuple[str, str]] = field(default_factory=list)  # (source name, context)

    @property
    def display_title(self) -> str:
        if self.item.title:
            return self.item.title
        for _, ctx in self.blurbs:
            if ctx:
                return ctx[:140] + ("…" if len(ctx) > 140 else "")
        return self.item.url or self.item.canonical_id


def _has_code_expr():
    return exists().where(ItemLink.from_item_id == Item.id, ItemLink.relation == "code")


def feed(session: Session, f: FeedFilters) -> list[FeedRow]:
    cutoff = datetime.now(UTC) - timedelta(days=f.days)
    agg = (
        select(
            Mention.item_id.label("item_id"),
            func.count(distinct(Mention.source_id)).label("n_sources"),
            func.count().label("n_mentions"),
            func.max(Mention.mentioned_at).label("last_seen"),
            func.array_agg(distinct(Source.name)).label("source_names"),
            func.bool_and(Source.key == "arxiv").label("arxiv_only"),
        )
        .join(Source, Source.id == Mention.source_id)
        .where(Mention.mentioned_at >= cutoff)
        .group_by(Mention.item_id)
    )
    if f.source:
        agg = agg.having(func.bool_or(Source.key == f.source))
    agg = agg.subquery()

    has_code = _has_code_expr()
    upvotes = func.coalesce(cast(Item.meta["hf_upvotes"].astext, Float), 0)
    stmt = (
        select(
            Item,
            agg.c.n_sources,
            agg.c.n_mentions,
            agg.c.last_seen,
            agg.c.source_names,
            has_code.label("has_code"),
        )
        .join(agg, agg.c.item_id == Item.id)
        .where(agg.c.n_sources >= f.min_sources)
    )
    if f.kind:
        stmt = stmt.where(Item.kind == f.kind)
    if f.has_code:
        stmt = stmt.where(or_(has_code, Item.kind == "repo"))
    if f.hide_arxiv_only and not f.source:
        stmt = stmt.where(~agg.c.arxiv_only)

    tsq = func.websearch_to_tsquery("english", f.q) if f.q else None
    if tsq is not None:
        stmt = stmt.where(Item.search.op("@@")(tsq))

    if f.sort == "relevance" and tsq is not None:
        order = [desc(func.ts_rank_cd(Item.search, tsq)), desc(agg.c.n_sources)]
    elif f.sort == "recent":
        order = [desc(agg.c.last_seen)]
    elif f.sort == "upvotes":
        order = [desc(upvotes), desc(agg.c.n_sources)]
    else:  # "signal": independent sources first, then community upvotes, then freshness
        order = [
            desc(agg.c.n_sources),
            desc(upvotes),
            desc(agg.c.n_mentions),
            desc(agg.c.last_seen),
        ]
    stmt = stmt.order_by(*order, Item.id).offset(f.offset).limit(PAGE_SIZE)

    rows = [
        FeedRow(
            item=r[0],
            n_sources=r[1],
            n_mentions=r[2],
            last_seen=r[3],
            source_names=sorted(r[4] or []),
            has_code=r[5],
        )
        for r in session.execute(stmt)
    ]
    _attach_blurbs(session, rows)
    return rows


def _attach_blurbs(session: Session, rows: list[FeedRow], per_item: int = 2) -> None:
    if not rows:
        return
    by_id = {r.item.id: r for r in rows}
    stmt = (
        select(Mention.item_id, Source.name, Mention.context)
        .join(Source, Source.id == Mention.source_id)
        .where(Mention.item_id.in_(by_id), Mention.context.is_not(None))
        .order_by(Mention.item_id, desc(Source.trust), desc(func.length(Mention.context)))
    )
    for item_id, source_name, context in session.execute(stmt):
        row = by_id[item_id]
        if _restates_title(context, row.item.title):
            continue
        if len(row.blurbs) < per_item and all(s != source_name for s, _ in row.blurbs):
            row.blurbs.append((source_name, context))


def _restates_title(context: str, title: str | None) -> bool:
    """A blurb that's just the title (common in link-list newsletters) adds nothing."""
    if not title:
        return False
    norm = lambda s: " ".join(s.lower().split())  # noqa: E731
    c, t = norm(context), norm(title)
    return t in c and len(c) < len(t) + 40


@dataclass
class ItemDetail:
    item: Item
    mentions: list[tuple[Mention, Source, RawDocument]]
    outgoing: list[tuple[str, Item]]
    incoming: list[tuple[str, Item]]


def item_detail(session: Session, item_id: int) -> ItemDetail | None:
    item = session.get(Item, item_id)
    if item is None:
        return None
    mentions = session.execute(
        select(Mention, Source, RawDocument)
        .join(Source, Source.id == Mention.source_id)
        .join(RawDocument, RawDocument.id == Mention.raw_document_id)
        .where(Mention.item_id == item_id)
        .order_by(desc(Mention.mentioned_at))
    ).all()
    outgoing = session.execute(
        select(ItemLink.relation, Item)
        .join(Item, Item.id == ItemLink.to_item_id)
        .where(ItemLink.from_item_id == item_id)
    ).all()
    incoming = session.execute(
        select(ItemLink.relation, Item)
        .join(Item, Item.id == ItemLink.from_item_id)
        .where(ItemLink.to_item_id == item_id)
    ).all()
    return ItemDetail(
        item=item,
        mentions=[tuple(m) for m in mentions],
        outgoing=[tuple(o) for o in outgoing],
        incoming=[tuple(i) for i in incoming],
    )


@dataclass
class SourceStats:
    source: Source
    docs: int
    mentions: int
    items: int
    unique_items: int  # items no other source mentioned in the window

    @property
    def unique_pct(self) -> float:
        return 100.0 * self.unique_items / self.items if self.items else 0.0


def source_stats(session: Session, days: int = 30) -> list[SourceStats]:
    """Per-source contribution, including how much of what it sends is unique.

    A newsletter whose items all appear elsewhere is a candidate to unsubscribe from.
    """
    cutoff = datetime.now(UTC) - timedelta(days=days)
    m_other = Mention.__table__.alias("m_other")
    unique_q = (
        select(Mention.source_id, func.count(distinct(Mention.item_id)))
        .where(
            Mention.mentioned_at >= cutoff,
            ~exists().where(
                and_(
                    m_other.c.item_id == Mention.item_id,
                    m_other.c.source_id != Mention.source_id,
                    m_other.c.mentioned_at >= cutoff,
                )
            ),
        )
        .group_by(Mention.source_id)
    )
    unique = dict(session.execute(unique_q).all())
    totals_q = (
        select(
            Mention.source_id,
            func.count(),
            func.count(distinct(Mention.item_id)),
        )
        .where(Mention.mentioned_at >= cutoff)
        .group_by(Mention.source_id)
    )
    totals = {sid: (n, ni) for sid, n, ni in session.execute(totals_q)}
    docs = dict(
        session.execute(
            select(RawDocument.source_id, func.count())
            .where(RawDocument.fetched_at >= cutoff)
            .group_by(RawDocument.source_id)
        ).all()
    )
    out = []
    ordered = select(Source).order_by(desc(Source.enabled), Source.kind, Source.key)
    for src in session.scalars(ordered):
        n_mentions, n_items = totals.get(src.id, (0, 0))
        out.append(
            SourceStats(src, docs.get(src.id, 0), n_mentions, n_items, unique.get(src.id, 0))
        )
    return out


def kinds(session: Session) -> list[str]:
    return list(session.scalars(select(distinct(Item.kind)).order_by(Item.kind)))


def enabled_sources(session: Session) -> list[Source]:
    return list(session.scalars(select(Source).where(Source.enabled).order_by(Source.name)))
