"""Map a URL to a canonical item identity: (canonical_id, kind, canonical_url).

Canonical IDs are what makes the same paper mentioned by arXiv, Hugging Face, a newsletter
and a tweet collapse into one item:

    arxiv:2610.31678            paper   (arxiv.org abs/pdf/html, alphaxiv, hf papers, ...)
    github:owner/repo           repo
    hf-model:owner/name         model
    hf-dataset:owner/name       dataset
    hf-space:owner/name         space
    tweet:1234567890            tweet
    doi:10.1234/abc             paper
    url:https://example.com/x   article (fallback)
"""

import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from dl.extract.url_canon import canonicalize_url

# New-style IDs (YYMM.NNNNN) and old-style (cs/0101001). Version suffix is dropped.
ARXIV_ID = r"(?P<id>\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?"
_ARXIV_ID_RE = re.compile(rf"^{ARXIV_ID}$")
_ARXIV_TEXT_RE = re.compile(rf"\barxiv:\s*{ARXIV_ID}", re.IGNORECASE)

_ARXIV_HOSTS = {
    "arxiv.org",
    "alphaxiv.org",
    "arxiv-sanity-lite.com",
    "ar5iv.labs.arxiv.org",
    "ar5iv.org",
    "chatpaper.com",
    "scholar-chat.com",
}
_ARXIV_PATH_RE = re.compile(rf"^/(?:abs|pdf|html|overview|paper)/{ARXIV_ID}(?:\.pdf)?/?$")

GITHUB_RESERVED = {
    "about",
    "apps",
    "blog",
    "collections",
    "contact",
    "customer-stories",
    "enterprise",
    "events",
    "explore",
    "features",
    "issues",
    "login",
    "marketplace",
    "new",
    "notifications",
    "orgs",
    "organizations",
    "pricing",
    "pulls",
    "readme",
    "search",
    "security",
    "settings",
    "signup",
    "site",
    "sponsors",
    "team",
    "topics",
    "trending",
    "users",
    "codespaces",
    "join",
    "resources",
    "solutions",
    "github-copilot",
}
HF_RESERVED = {
    "blog",
    "docs",
    "learn",
    "papers",
    "posts",
    "collections",
    "join",
    "login",
    "settings",
    "organizations",
    "pricing",
    "tasks",
    "models",
    "datasets",
    "spaces",
    "chat",
    "api",
    "enterprise",
    "inference-endpoints",
    "new",
    "privacy",
    "terms-of-service",
    "huggingface",
}

_TWEET_PATH_RE = re.compile(r"^/(?:[A-Za-z0-9_]{1,15}|i/web|i)/status(?:es)?/(\d+)")


@dataclass(frozen=True)
class CanonicalRef:
    canonical_id: str
    kind: str
    url: str


def arxiv_url(arxiv_id: str) -> str:
    return f"https://arxiv.org/abs/{arxiv_id}"


def normalize_arxiv_id(raw: str) -> str | None:
    m = _ARXIV_ID_RE.match(raw.strip())
    return m.group("id") if m else None


def find_arxiv_ids_in_text(text: str) -> list[str]:
    """IDs written as `arXiv:2610.31678` in prose (common in newsletters and abstracts)."""
    seen: dict[str, None] = {}
    for m in _ARXIV_TEXT_RE.finditer(text or ""):
        seen.setdefault(m.group("id"), None)
    return list(seen)


def _two_segments(path: str) -> tuple[str, str] | None:
    segs = [s for s in path.split("/") if s]
    if len(segs) < 2:
        return None
    return segs[0], segs[1]


def classify_url(url: str) -> CanonicalRef | None:
    """Return the canonical identity for `url`, or None if it isn't a usable web URL."""
    canon = canonicalize_url(url)
    if canon is None:
        return None
    parts = urlsplit(canon)
    host, path = parts.netloc, unquote(parts.path)

    if host in _ARXIV_HOSTS:
        m = _ARXIV_PATH_RE.match(path)
        if m:
            aid = m.group("id")
            return CanonicalRef(f"arxiv:{aid}", "paper", arxiv_url(aid))

    if host == "huggingface.co":
        segs = [s for s in path.split("/") if s]
        if len(segs) >= 2 and segs[0] == "papers":
            aid = normalize_arxiv_id(segs[1])
            if aid:
                return CanonicalRef(f"arxiv:{aid}", "paper", arxiv_url(aid))
        if len(segs) >= 3 and segs[0] in ("datasets", "spaces"):
            kind = "dataset" if segs[0] == "datasets" else "space"
            owner, name = segs[1], segs[2]
            return CanonicalRef(
                f"hf-{kind}:{owner}/{name}",
                kind,
                f"https://huggingface.co/{segs[0]}/{owner}/{name}",
            )
        if len(segs) >= 2 and segs[0] not in HF_RESERVED:
            owner, name = segs[0], segs[1]
            return CanonicalRef(
                f"hf-model:{owner}/{name}", "model", f"https://huggingface.co/{owner}/{name}"
            )

    if host == "github.com":
        pair = _two_segments(path)
        if pair and pair[0].lower() not in GITHUB_RESERVED:
            owner, repo = pair[0], pair[1].removesuffix(".git")
            slug = f"{owner}/{repo}".lower()
            return CanonicalRef(f"github:{slug}", "repo", f"https://github.com/{slug}")

    if host == "x.com":
        m = _TWEET_PATH_RE.match(path)
        if m:
            user = path.split("/")[1]
            tweet_url = f"https://x.com/{user}/status/{m.group(1)}"
            return CanonicalRef(f"tweet:{m.group(1)}", "tweet", tweet_url)

    if host in ("doi.org", "dx.doi.org") and path.startswith("/10."):
        doi = path[1:].lower()
        # arXiv's own DOIs: 10.48550/arXiv.2610.31678
        if doi.startswith("10.48550/arxiv."):
            aid = normalize_arxiv_id(doi.removeprefix("10.48550/arxiv."))
            if aid:
                return CanonicalRef(f"arxiv:{aid}", "paper", arxiv_url(aid))
        return CanonicalRef(f"doi:{doi}", "paper", f"https://doi.org/{doi}")

    return CanonicalRef(f"url:{canon}", "article", canon)
