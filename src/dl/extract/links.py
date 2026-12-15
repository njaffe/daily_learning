"""Pull outbound links, with their surrounding commentary, out of newsletter/blog HTML.

Each link becomes a candidate mention. The context is the text of the nearest block-level
ancestor (the blurb the newsletter wrote about the link), which is what lets a story show
"what each source said". Phase 2 adds LLM-assisted splitting for messy layouts.
"""

import re
from dataclasses import dataclass

from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

BLOCK_TAGS = {"p", "li", "blockquote", "td", "h1", "h2", "h3", "h4", "h5", "h6", "dd", "figcaption"}
CONTEXT_MAX_CHARS = 600

# Boilerplate links every newsletter carries.
_JUNK_ANCHOR_RE = re.compile(
    r"^(unsubscribe|manage (your )?(subscription|preferences)|view (this )?(email |post )?in "
    r"(your )?browser|read (it )?online|share|subscribe( now)?|forward(ed)?( this)?|"
    r"like|comment|restack|leave a comment|upgrade( to paid)?|sign up|log ?in|"
    r"give a gift subscription|get the app|start writing|download the app|"
    r"click here|here|link|source|twitter|x|linkedin|facebook|youtube|instagram|threads|"
    r"\[?\d+\]?)$",
    re.IGNORECASE,
)
_ALWAYS_JUNK_ANCHORS = {
    "unsubscribe",
    "share",
    "subscribe",
    "subscribe now",
    "like",
    "comment",
    "restack",
    "leave a comment",
    "upgrade to paid",
}
_JUNK_URL_RE = re.compile(
    r"(/subscribe\b|/unsubscribe|/action/disable_email|/account|/share\?|"
    r"substack\.com/(app-link|redirect|refer|sign-in)|support\.substack\.com|"
    r"buttondown\.(email|com)/(ainews/)?(archive|unsubscribe|management)|"
    r"(facebook|linkedin)\.com/(sharer|share|shareArticle)|x\.com/intent/|"
    r"twitter\.com/(intent|share)|mailto:|^#|/i/lists/|"
    r"\.(png|jpe?g|gif|webp|svg)(\?|$))",
    re.IGNORECASE,
)

_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class ExtractedLink:
    url: str
    anchor_text: str
    context: str


def _clean(text: str) -> str:
    return _WS_RE.sub(" ", text or "").strip()


def _block_context(node: Node) -> str:
    cur: Node | None = node.parent
    while cur is not None and cur.tag not in BLOCK_TAGS and cur.tag not in ("body", "html"):
        cur = cur.parent
    if cur is None or cur.tag in ("body", "html"):
        cur = node.parent or node
    text = _clean(cur.text(separator=" "))
    if len(text) > CONTEXT_MAX_CHARS:
        text = text[: CONTEXT_MAX_CHARS - 1].rstrip() + "…"
    return text


def extract_links(html: str, *, skip_hosts: set[str] | None = None) -> list[ExtractedLink]:
    """Return outbound links in document order, first occurrence per URL wins."""
    if not html:
        return []
    tree = HTMLParser(html)
    skip_hosts = skip_hosts or set()
    seen: set[str] = set()
    out: list[ExtractedLink] = []
    for a in tree.css("a[href]"):
        href = (a.attributes.get("href") or "").strip()
        if not href.lower().startswith(("http://", "https://")):
            continue
        if _JUNK_URL_RE.search(href):
            continue
        anchor = _clean(a.text(separator=" "))
        context = _block_context(a)
        # Bare "[1]" or "here" style anchors can still be real links -- keep them only if the
        # surrounding block says something about them.
        if (
            anchor
            and _JUNK_ANCHOR_RE.match(anchor)
            and (len(context) < 40 or anchor.lower() in _ALWAYS_JUNK_ANCHORS)
        ):
            continue
        host = re.sub(r"^https?://(www\.)?", "", href).split("/")[0].lower()
        if host in skip_hosts:
            continue
        if href in seen:
            continue
        seen.add(href)
        out.append(ExtractedLink(url=href, anchor_text=anchor, context=context))
    return out


def is_descriptive_anchor(anchor: str | None) -> bool:
    """Good enough to stand in as a title until an authoritative source names the item."""
    if not anchor or len(anchor) < 8 or _JUNK_ANCHOR_RE.match(anchor):
        return False
    return len(anchor.split()) >= 2 or "/" in anchor  # "owner/repo" style anchors are fine


def html_to_text(html: str) -> str:
    if not html:
        return ""
    tree = HTMLParser(html)
    for tag in tree.css("script, style"):
        tag.decompose()
    root = tree.body or tree.root
    return _clean(root.text(separator=" ")) if root else ""
