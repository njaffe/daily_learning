from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from dl.adapters import RawDoc, get_adapter
from dl.config import SourceConfig, load_sources
from dl.settings import PROJECT_ROOT

FIXTURES = Path(__file__).parent / "fixtures"


def mock_http(routes: dict[str, httpx.Response]) -> httpx.Client:
    """Client whose responses are looked up by URL path."""

    def handler(request: httpx.Request) -> httpx.Response:
        for prefix, resp in routes.items():
            if request.url.path.startswith(prefix):
                return resp
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def cfg(adapter: str, kind: str = "newsletter", **options) -> SourceConfig:
    return SourceConfig(key="test", name="Test", adapter=adapter, kind=kind, options=options)


def test_sources_yaml_is_valid():
    sources = load_sources(PROJECT_ROOT / "config" / "sources.yaml")
    assert {s.key for s in sources} >= {"arxiv", "hf-daily-papers", "latent-space"}
    http = httpx.Client()
    for s in sources:
        get_adapter(s, http)  # every configured adapter exists


# ---- arXiv ------------------------------------------------------------------------


def test_arxiv_fetch_filters_announce_types_and_parses():
    http = mock_http(
        {"/rss/": httpx.Response(200, content=(FIXTURES / "arxiv_rss.xml").read_bytes())}
    )
    adapter = get_adapter(cfg("arxiv", "papers"), http)
    docs = list(adapter.fetch(None))
    assert [d.payload["announce_type"] for d in docs] == ["new", "new", "cross"]  # replace dropped
    first = docs[0]
    assert first.external_id == "2610.31678v1"
    assert first.payload["arxiv_id"] == "2610.31678"
    assert first.content_text.startswith("Many LLM studies")
    assert "Announce Type" not in first.content_text
    assert docs[1].payload["authors"][:2] == ["Woojin Lee", "Yoonkyu Woo"]
    assert "cs.CL" in first.payload["categories"]


def test_arxiv_extract_links_code_from_abstract():
    adapter = get_adapter(cfg("arxiv", "papers"), httpx.Client())
    raw = RawDoc(
        external_id="2610.00001v1",
        title="A Paper",
        content_text="We do X. Code is available at https://github.com/Foo/Bar.",
        payload={"arxiv_id": "2610.00001", "authors": ["A"], "categories": ["cs.LG"]},
    )
    paper, repo = adapter.extract(raw)
    assert paper.canonical_id == "arxiv:2610.00001" and paper.authoritative
    assert repo.canonical_id == "github:foo/bar" and not repo.mention
    assert paper.links == [("code", "github:foo/bar")]


# ---- Hugging Face Daily Papers ------------------------------------------------------


def test_hf_daily_papers():
    body = (FIXTURES / "hf_daily_papers.json").read_bytes()
    http = mock_http({"/api/daily_papers": httpx.Response(200, content=body)})
    adapter = get_adapter(cfg("hf_daily_papers", "papers", backfill_days=0), http)
    docs = list(adapter.fetch(None))
    assert len(docs) == 2
    paper, repo = adapter.extract(docs[0])
    assert paper.canonical_id == "arxiv:2610.30524"
    assert paper.meta["hf_upvotes"] >= 1
    assert paper.meta["project_page"].startswith("https://")
    assert repo.canonical_id == "github:formalcert-ai/llm2cert"
    assert paper.links == [("code", repo.canonical_id)]


# ---- RSS ------------------------------------------------------------------------------


def newsletter_doc(title="Issue #42") -> RawDoc:
    return RawDoc(
        external_id="post-42",
        url="https://example.substack.com/p/this-issue",
        title=title,
        published_at=datetime(2026, 10, 25, tzinfo=UTC),
        content_html=(FIXTURES / "newsletter.html").read_text(),
        payload={"authors": ["Jane"], "description": "This week: inference stacks."},
    )


def by_id(cands):
    return {c.canonical_id: c for c in cands}


def test_rss_newsletter_extracts_self_and_links():
    adapter = get_adapter(cfg("rss", url="https://example.substack.com/feed"), httpx.Client())
    cands = by_id(adapter.extract(newsletter_doc()))

    me = cands["url:https://example.substack.com/p/this-issue"]
    assert me.role == "self" and me.authoritative and me.summary == "This week: inference stacks."

    assert cands["github:deepseek-ai/deepinfer"].title == "deepseek-ai/deepinfer"
    paper = cands["arxiv:2610.31678"]
    assert paper.title == "Validating the Comparison, Not Just the Scorer"
    assert not paper.authoritative
    assert cands["tweet:1234567890123"].title == "@karpathy"
    assert "hf-model:Qwen/Qwen-Drive-1.0-4B" in cands
    assert "arxiv:2609.00111" in cands  # cited in prose without a link
    assert "BEV perception" in cands["arxiv:2609.00111"].context
    # links back to the newsletter's own site are skipped by default
    assert "url:https://example.substack.com/p/older-issue" not in cands


def test_rss_self_item_skip_title():
    adapter = get_adapter(
        cfg("rss", url="https://x/feed", self_item_skip_title=r"^\[AINews\]"), httpx.Client()
    )
    cands = by_id(adapter.extract(newsletter_doc(title="[AINews] Busy day")))
    assert all(c.role == "link" for c in cands.values())
    assert "github:deepseek-ai/deepinfer" in cands


def test_rss_blog_defaults_to_no_link_extraction():
    adapter = get_adapter(cfg("rss", kind="blog", url="https://x/feed"), httpx.Client())
    assert [c.role for c in adapter.extract(newsletter_doc())] == ["self"]


@pytest.mark.parametrize("age_days, expected", [(1, 1), (30, 0)])
def test_rss_fetch_respects_max_age(age_days, expected):
    published = datetime.now(UTC).replace(microsecond=0)
    published -= timedelta(days=age_days)
    feed = f"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
      <item><title>Post</title><link>https://blog.example.com/p</link><guid>p1</guid>
      <pubDate>{published.strftime("%a, %d %b %Y %H:%M:%S +0000")}</pubDate>
      <description>hi</description></item></channel></rss>"""
    http = mock_http({"/feed": httpx.Response(200, content=feed.encode())})
    adapter = get_adapter(cfg("rss", url="https://blog.example.com/feed", max_age_days=14), http)
    assert len(list(adapter.fetch(None))) == expected
