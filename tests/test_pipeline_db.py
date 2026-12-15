from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import func, select

from dl.adapters import ItemCandidate, get_adapter
from dl.config import SourceConfig
from dl.db.models import Item, ItemLink, Mention
from dl.pipeline.ingest import SourceResult, process_pending, store_documents, sync_sources
from dl.pipeline.resolve import apply_candidates
from dl.web import queries
from tests.test_adapters import newsletter_doc

pytestmark = pytest.mark.db

NEWSLETTER = SourceConfig(
    key="news",
    name="News",
    adapter="rss",
    kind="newsletter",
    trust=0.8,
    options={"url": "https://example.substack.com/feed"},
)
OTHER = SourceConfig(
    key="other",
    name="Other",
    adapter="rss",
    kind="newsletter",
    trust=0.5,
    options={"url": "https://other.example.com/feed"},
)


@pytest.fixture
def sources(session):
    return sync_sources(session, [NEWSLETTER, OTHER])


def ingest_doc(session, source, cfg, doc):
    res = SourceResult(key=cfg.key)
    store_documents(session, source, [doc], res)
    process_pending(session, source, get_adapter(cfg, httpx.Client()), res)
    return res


def test_ingest_dedupes_by_content_hash(session, sources):
    src = sources["news"]
    first = ingest_doc(session, src, NEWSLETTER, newsletter_doc())
    again = ingest_doc(session, src, NEWSLETTER, newsletter_doc())
    assert (first.new, first.processed) == (1, 1)
    assert (again.new, again.unchanged, again.processed) == (0, 1, 0)
    assert first.mentions == 6  # self + repo + paper + tweet + model + prose arXiv ID


def test_changed_document_is_reprocessed_and_mentions_replaced(session, sources):
    src = sources["news"]
    ingest_doc(session, src, NEWSLETTER, newsletter_doc())
    doc = newsletter_doc()
    doc.content_html = '<p>Only <a href="https://github.com/foo/bar">foo/bar</a> this week.</p>'
    res = ingest_doc(session, src, NEWSLETTER, doc)
    assert (res.updated, res.processed, res.mentions) == (1, 1, 2)  # self + repo
    n = session.scalar(select(func.count()).select_from(Mention).where(Mention.source_id == src.id))
    assert n == 2


def test_cross_source_mentions_attach_to_one_item(session, sources):
    ingest_doc(session, sources["news"], NEWSLETTER, newsletter_doc())
    other = newsletter_doc()
    other.url, other.external_id = "https://other.example.com/p/1", "other-1"
    other.content_html = '<p>See <a href="https://arxiv.org/abs/2610.31678v1">this paper</a>.</p>'
    ingest_doc(session, sources["other"], OTHER, other)

    paper = session.scalar(select(Item).where(Item.canonical_id == "arxiv:2610.31678"))
    assert {m.source_id for m in paper.mentions} == {sources["news"].id, sources["other"].id}

    rows = queries.feed(session, queries.FeedFilters(days=3650, min_sources=2))
    assert [r.item.canonical_id for r in rows] == ["arxiv:2610.31678"]
    assert rows[0].n_sources == 2


def test_authoritative_candidate_overrides_anchor_text(session, sources):
    raw_doc_src = sources["news"]
    ingest_doc(session, raw_doc_src, NEWSLETTER, newsletter_doc())
    item = session.scalar(select(Item).where(Item.canonical_id == "arxiv:2610.31678"))
    assert item.title == "Validating the Comparison, Not Just the Scorer"
    assert not item.authoritative

    raw = item.mentions[0].raw_document
    apply_candidates(
        session,
        raw,
        [
            ItemCandidate(
                canonical_id="arxiv:2610.31678",
                kind="paper",
                url=None,
                role="self",
                authoritative=True,
                title="Validating the Comparison, Not Just the Scorer: Why Overall Accuracy Can Mislead",
                summary="Many LLM studies...",
                authors=["Ancil Crayton"],
                published_at=datetime(2026, 10, 26, tzinfo=UTC),
                meta={"hf_upvotes": 3},
            )
        ],
    )
    session.refresh(item)
    assert item.authoritative and item.title.endswith("Can Mislead")
    assert item.summary == "Many LLM studies..."
    assert item.url == "https://arxiv.org/abs/2610.31678"  # kept when candidate has none

    # A later newsletter anchor must not clobber the authoritative title.
    apply_candidates(
        session,
        raw,
        [
            ItemCandidate(
                canonical_id="arxiv:2610.31678",
                kind="paper",
                url=None,
                title="cool paper",
            )
        ],
    )
    session.refresh(item)
    assert item.title.endswith("Can Mislead")
    assert item.meta["hf_upvotes"] == 3


def test_code_links_and_source_stats(session, sources):
    src = sources["news"]
    ingest_doc(session, src, NEWSLETTER, newsletter_doc())
    raw = session.scalars(select(Mention)).first().raw_document
    apply_candidates(
        session,
        raw,
        [
            ItemCandidate("arxiv:2610.31678", "paper", None, links=[("code", "github:foo/bar")]),
            ItemCandidate("github:foo/bar", "repo", "https://github.com/foo/bar", mention=False),
        ],
    )
    assert session.scalar(select(func.count()).select_from(ItemLink)) == 1
    rows = queries.feed(session, queries.FeedFilters(days=3650, has_code=True, kind="paper"))
    assert [r.item.canonical_id for r in rows] == ["arxiv:2610.31678"]

    stats = {s.source.key: s for s in queries.source_stats(session, days=3650)}
    assert stats["news"].unique_items == stats["news"].items > 0
    assert stats["other"].items == 0
