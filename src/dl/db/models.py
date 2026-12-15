"""Database schema.

The core chain is  Source -> RawDocument -> Mention -> Item -> Story:

- A RawDocument is one thing fetched (an RSS entry, an arXiv listing entry, a newsletter email).
- An Item is a canonical entity (paper, repo, article, ...) keyed by `canonical_id`,
  e.g. "arxiv:2610.31678", "github:owner/repo", "url:https://example.com/post".
- A Mention records that a raw document referenced an item, with the surrounding commentary.
  Cross-source mention counts are the main importance signal.
- A Story groups related items (paper + repo + blog post + discussion). Filled in Phase 2.
"""

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

EMBEDDING_DIM = 768

ITEM_KINDS = (
    "paper",
    "repo",
    "article",
    "model",
    "dataset",
    "space",
    "post",
    "tweet",
    "release",
)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSONB, list[Any]: JSONB}


def _now_col() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    adapter: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))
    trust: Mapped[float] = mapped_column(Float, default=0.5)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    options: Mapped[dict[str, Any]] = mapped_column(default=dict)
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now_col()


class RawDocument(Base):
    __tablename__ = "raw_documents"
    __table_args__ = (UniqueConstraint("source_id", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    external_id: Mapped[str] = mapped_column(String(512))
    url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    content_html: Mapped[str | None] = mapped_column(Text)
    content_text: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    content_hash: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = _now_col()
    # NULL means "needs (re)processing" -- reset whenever the content hash changes.
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    source: Mapped[Source] = relationship()


class Story(Base):
    __tablename__ = "stories"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    score: Mapped[float | None] = mapped_column(Float)
    first_seen_at: Mapped[datetime] = _now_col()
    updated_at: Mapped[datetime] = _now_col()


class Item(Base):
    __tablename__ = "items"
    __table_args__ = (
        Index("ix_items_search", "search", postgresql_using="gin"),
        Index("ix_items_kind_first_seen", "kind", "first_seen_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_id: Mapped[str] = mapped_column(String(512), unique=True)
    kind: Mapped[str] = mapped_column(String(32))
    url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    authors: Mapped[list[Any]] = mapped_column(default=list)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Source-namespaced facts, e.g. {"hf_upvotes": 42, "arxiv_categories": [...]}.
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", default=dict)
    # True once an authoritative source (arXiv, HF, the post's own feed) has described the item;
    # until then title/summary may just be anchor text from a newsletter link.
    authoritative: Mapped[bool] = mapped_column(Boolean, default=False)
    story_id: Mapped[int | None] = mapped_column(ForeignKey("stories.id", ondelete="SET NULL"))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    search: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english', coalesce(title, '')), 'A') || "
            "setweight(to_tsvector('english', coalesce(summary, '')), 'B')",
            persisted=True,
        ),
    )
    first_seen_at: Mapped[datetime] = _now_col()
    updated_at: Mapped[datetime] = _now_col()

    mentions: Mapped[list["Mention"]] = relationship(back_populates="item")
    story: Mapped[Story | None] = relationship()


class ItemLink(Base):
    """Directed relation between items, e.g. paper --code--> repo."""

    __tablename__ = "item_links"

    from_item_id: Mapped[int] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), primary_key=True
    )
    to_item_id: Mapped[int] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), primary_key=True
    )
    relation: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now_col()

    to_item: Mapped[Item] = relationship(foreign_keys=[to_item_id])
    from_item: Mapped[Item] = relationship(foreign_keys=[from_item_id])


class Mention(Base):
    __tablename__ = "mentions"
    __table_args__ = (
        UniqueConstraint("item_id", "raw_document_id"),
        Index("ix_mentions_source_item", "source_id", "item_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), index=True)
    raw_document_id: Mapped[int] = mapped_column(
        ForeignKey("raw_documents.id", ondelete="CASCADE"), index=True
    )
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    # "self": the document *is* this item (a blog post, an arXiv listing).
    # "link": the document links to it (a newsletter blurb).
    role: Mapped[str] = mapped_column(String(16))
    anchor_text: Mapped[str | None] = mapped_column(Text)
    context: Mapped[str | None] = mapped_column(Text)
    mentioned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now_col()

    item: Mapped[Item] = relationship(back_populates="mentions")
    source: Mapped[Source] = relationship()
    raw_document: Mapped[RawDocument] = relationship()


# ---- Used from Phase 2 onward ---------------------------------------------------


class Enrichment(Base):
    """Cached third-party metadata (Semantic Scholar, GitHub stats snapshots, HF Hub)."""

    __tablename__ = "enrichments"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(64))
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    fetched_at: Mapped[datetime] = _now_col()


class Summary(Base):
    """LLM output attached to an item or story (triage line, paper card, code card, ...)."""

    __tablename__ = "summaries"
    __table_args__ = (UniqueConstraint("target_type", "target_id", "level", "input_hash"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    target_type: Mapped[str] = mapped_column(String(16))  # "item" | "story"
    target_id: Mapped[int] = mapped_column(Integer)
    # "triage" | "story" | "paper_card" | "code_card"
    level: Mapped[str] = mapped_column(String(32))
    input_hash: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    content: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = _now_col()


class Feedback(Base):
    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    target_type: Mapped[str] = mapped_column(String(16))
    target_id: Mapped[int] = mapped_column(Integer)
    signal: Mapped[str] = mapped_column(String(32))  # up | down | save | more_like | less_like
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now_col()


class Watchlist(Base):
    __tablename__ = "watchlists"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    query: Mapped[dict[str, Any]] = mapped_column(default=dict)
    mute: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _now_col()


class LLMRun(Base):
    __tablename__ = "llm_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    step: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = _now_col()
