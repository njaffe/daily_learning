"""Hugging Face Daily Papers: community-curated papers with upvotes and linked code."""

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta

from dl.adapters.base import ItemCandidate, RawDoc, SourceAdapter, register
from dl.extract.ids import arxiv_url, classify_url, normalize_arxiv_id

API_URL = "https://huggingface.co/api/daily_papers"
DEFAULT_BACKFILL_DAYS = 7


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


@register("hf_daily_papers")
class HFDailyPapersAdapter(SourceAdapter):
    """Options: backfill_days (default 7) -- how far back to look on the first fetch.

    Upvotes keep changing for a few days, so we always refetch the last two days; changed
    payloads get reprocessed and the paper's hf_upvotes metadata is updated.
    """

    def fetch(self, since: datetime | None) -> Iterable[RawDoc]:
        today = datetime.now(UTC).date()
        backfill = self.options.get("backfill_days", DEFAULT_BACKFILL_DAYS)
        start = today - timedelta(days=backfill)
        if since is not None:
            start = max(start, since.date() - timedelta(days=2))
        day = start
        while day <= today:
            yield from self._fetch_day(day)
            day += timedelta(days=1)

    def _fetch_day(self, day: date) -> Iterable[RawDoc]:
        resp = self.http.get(API_URL, params={"date": day.isoformat(), "limit": 100})
        resp.raise_for_status()
        for entry in resp.json():
            paper = entry.get("paper") or {}
            aid = normalize_arxiv_id(paper.get("id", ""))
            if not aid:
                continue
            yield RawDoc(
                external_id=aid,
                url=f"https://huggingface.co/papers/{aid}",
                title=paper.get("title") or entry.get("title"),
                published_at=_parse_ts(paper.get("submittedOnDailyAt"))
                or _parse_ts(entry.get("publishedAt")),
                content_text=paper.get("summary"),
                payload={
                    "arxiv_id": aid,
                    "authors": [a["name"] for a in paper.get("authors", []) if a.get("name")],
                    "paper_published_at": paper.get("publishedAt"),
                    "upvotes": paper.get("upvotes", 0),
                    "num_comments": entry.get("numComments", 0),
                    "github_repo": paper.get("githubRepo"),
                    "github_stars": paper.get("githubStars"),
                    "project_page": paper.get("projectPage"),
                    "ai_summary": paper.get("ai_summary"),
                    "ai_keywords": paper.get("ai_keywords") or [],
                    "organization": (paper.get("organization") or {}).get("fullname")
                    or (paper.get("organization") or {}).get("name"),
                    "thumbnail": entry.get("thumbnail"),
                },
            )

    def extract(self, raw: RawDoc) -> list[ItemCandidate]:
        p = raw.payload
        aid = p["arxiv_id"]
        meta = {
            "hf_upvotes": p.get("upvotes", 0),
            "hf_num_comments": p.get("num_comments", 0),
            "hf_daily_date": raw.published_at.date().isoformat() if raw.published_at else None,
            "hf_ai_summary": p.get("ai_summary"),
            "hf_ai_keywords": p.get("ai_keywords", []),
            "hf_organization": p.get("organization"),
            "project_page": p.get("project_page"),
            "thumbnail": p.get("thumbnail"),
        }
        paper = ItemCandidate(
            canonical_id=f"arxiv:{aid}",
            kind="paper",
            url=arxiv_url(aid),
            role="self",
            authoritative=True,
            title=raw.title,
            summary=raw.content_text,
            authors=p.get("authors", []),
            published_at=_parse_ts(p.get("paper_published_at")),
            meta={k: v for k, v in meta.items() if v not in (None, [], "")},
        )
        out = [paper]
        repo = classify_url(p["github_repo"]) if p.get("github_repo") else None
        if repo and repo.kind == "repo":
            repo_meta = {"github_stars": p["github_stars"]} if p.get("github_stars") else {}
            out.append(
                ItemCandidate(repo.canonical_id, repo.kind, repo.url, meta=repo_meta, mention=False)
            )
            paper.links.append(("code", repo.canonical_id))
        return out
