"""URL normalization so the same page reached through different links dedupes to one item.

Redirect/tracking-link resolution (newsletter click trackers) needs network access and lives
in Phase 2; this module is pure string manipulation.
"""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = {
    # ad/click ids
    *("fbclid", "gclid", "dclid", "msclkid", "yclid", "igshid"),
    # email platforms (Mailchimp, Marketo, HubSpot)
    *("mc_cid", "mc_eid", "mkt_tok", "_hsenc", "_hsmi", "hsctatracking"),
    # generic referral tags
    *("ref", "ref_src", "ref_url", "referrer", "source", "src", "cmpid", "campaign", "spm"),
    *("share", "sharing", "utm_id"),
    # x.com share params
    *("s", "t"),
    # substack
    *("triedredirect", "publication_id", "post_id", "isfreemail", "r", "token"),
}
TRACKING_PREFIXES = ("utm_", "__s", "oly_", "vero_", "_bhlid")

HOST_ALIASES = {
    "twitter.com": "x.com",
    "mobile.twitter.com": "x.com",
    "mobile.x.com": "x.com",
    "m.youtube.com": "youtube.com",
    "youtu.be": "youtube.com",  # path handled below
    "old.reddit.com": "reddit.com",
    "new.reddit.com": "reddit.com",
    "np.reddit.com": "reddit.com",
    "export.arxiv.org": "arxiv.org",
}

# Query strings that carry the identity of the page and must survive.
KEEP_PARAMS = {
    "youtube.com": {"v", "list"},
    "news.ycombinator.com": {"id"},
}


def _is_tracking(key: str) -> bool:
    k = key.lower()
    return k in TRACKING_PARAMS or k.startswith(TRACKING_PREFIXES)


def canonicalize_url(url: str) -> str | None:
    """Return a normalized absolute http(s) URL, or None if `url` isn't one."""
    url = (url or "").strip()
    if not url:
        return None
    if url.startswith("//"):
        url = "https:" + url
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None

    host = parts.hostname.lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    host = HOST_ALIASES.get(host, host)

    path = parts.path or "/"
    if parts.hostname.lower() == "youtu.be" and path.strip("/"):
        query_pairs = [("v", path.strip("/"))]
        path = "/watch"
    else:
        query_pairs = parse_qsl(parts.query, keep_blank_values=False)

    keep = KEEP_PARAMS.get(host)
    if keep is not None:
        query_pairs = [(k, v) for k, v in query_pairs if k in keep]
    else:
        query_pairs = [(k, v) for k, v in query_pairs if not _is_tracking(k)]

    if len(path) > 1:
        path = path.rstrip("/")

    port = parts.port
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    query = urlencode(sorted(query_pairs))
    return urlunsplit(("https", netloc, path, query, ""))
