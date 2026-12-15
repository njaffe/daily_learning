from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from dl.db import session_scope
from dl.web import queries
from dl.web.queries import PAGE_SIZE, FeedFilters

HERE = Path(__file__).parent

app = FastAPI(title="daily_learning")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


def _ago(dt: datetime | None) -> str:
    if dt is None:
        return ""
    secs = (datetime.now(UTC) - dt).total_seconds()
    if secs < 3600:
        return f"{max(1, int(secs // 60))}m ago"
    if secs < 86400:
        return f"{int(secs // 3600)}h ago"
    return f"{int(secs // 86400)}d ago"


templates.env.filters["ago"] = _ago


def feed_filters(
    q: str = "",
    kind: str = "",
    source: str = "",
    days: Annotated[int, Query(ge=1, le=365)] = 3,
    min_sources: Annotated[int, Query(ge=1, le=20)] = 1,
    has_code: bool = False,
    scope: str = "curated",
    sort: str = "signal",
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FeedFilters:
    if sort not in ("signal", "recent", "upvotes", "relevance"):
        sort = "signal"
    return FeedFilters(
        q=q.strip(),
        kind=kind,
        source=source,
        days=days,
        min_sources=min_sources,
        has_code=has_code,
        hide_arxiv_only=(scope != "all"),
        sort=sort,
        offset=offset,
    )


def _next_url(request: Request, f: FeedFilters, n_rows: int) -> str | None:
    if n_rows < PAGE_SIZE:
        return None
    params = dict(request.query_params)
    params["offset"] = str(f.offset + PAGE_SIZE)
    return "/feed/results?" + urlencode(params)


@app.get("/", response_class=HTMLResponse)
def feed_page(request: Request, f: Annotated[FeedFilters, Depends(feed_filters)]):
    with session_scope() as s:
        rows = queries.feed(s, f)
        ctx = {
            "f": f,
            "rows": rows,
            "next_url": _next_url(request, f, len(rows)),
            "kinds": queries.kinds(s),
            "sources": queries.enabled_sources(s),
        }
        return templates.TemplateResponse(request, "feed.html", ctx)


@app.get("/feed/results", response_class=HTMLResponse)
def feed_results(request: Request, f: Annotated[FeedFilters, Depends(feed_filters)]):
    with session_scope() as s:
        rows = queries.feed(s, f)
        ctx = {"f": f, "rows": rows, "next_url": _next_url(request, f, len(rows))}
        return templates.TemplateResponse(request, "_results.html", ctx)


@app.get("/items/{item_id}", response_class=HTMLResponse)
def item_page(request: Request, item_id: int):
    with session_scope() as s:
        detail = queries.item_detail(s, item_id)
        if detail is None:
            raise HTTPException(404, "item not found")
        return templates.TemplateResponse(request, "item.html", {"d": detail})


@app.get("/sources", response_class=HTMLResponse)
def sources_page(request: Request, days: Annotated[int, Query(ge=1, le=365)] = 30):
    with session_scope() as s:
        stats = queries.source_stats(s, days=days)
        return templates.TemplateResponse(request, "sources.html", {"stats": stats, "days": days})


@app.get("/healthz")
def healthz():
    return {"ok": True}
