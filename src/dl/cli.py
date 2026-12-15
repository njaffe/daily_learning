"""`dl` command line: database setup, ingestion, the web app and a simple scheduler."""

import logging
import time
from typing import Annotated

import typer
from sqlalchemy import func, select

from dl.settings import PROJECT_ROOT

app = typer.Typer(no_args_is_help=True, add_completion=False)

SourceOpt = Annotated[
    list[str] | None, typer.Option("--source", "-s", help="Source key (repeatable). Default: all.")
]


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _print_run(result) -> None:
    for r in result.sources:
        status = typer.style("ERROR", fg="red") if r.error else typer.style("ok", fg="green")
        typer.echo(
            f"{r.key:<22} {status:>5}  new={r.new:<4} updated={r.updated:<4} "
            f"unchanged={r.unchanged:<4} processed={r.processed:<4} mentions={r.mentions}"
        )
        if r.error:
            typer.echo(f"    {r.error}")


@app.command("db-upgrade")
def db_upgrade() -> None:
    """Apply database migrations."""
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "head")


@app.command()
def ingest(
    source: SourceOpt = None,
    no_process: Annotated[bool, typer.Option(help="Fetch only; skip processing.")] = False,
    verbose: bool = False,
) -> None:
    """Fetch sources and turn new documents into items and mentions."""
    from dl.pipeline.ingest import run

    _setup_logging(verbose)
    _print_run(run(source, process=not no_process))


@app.command()
def process(
    source: SourceOpt = None,
    reprocess: Annotated[
        bool, typer.Option(help="Reprocess every stored document, not just pending ones.")
    ] = False,
    verbose: bool = False,
) -> None:
    """Re-run extraction on stored documents (no network). Use after improving an adapter."""
    from dl.pipeline.ingest import run

    _setup_logging(verbose)
    _print_run(run(source, fetch=False, reprocess=reprocess))


@app.command()
def stats() -> None:
    """Counts of items by kind and mentions by source."""
    from dl.db import session_scope
    from dl.db.models import Item, Mention, RawDocument, Source

    with session_scope() as s:
        typer.echo("items by kind:")
        for kind, n in s.execute(
            select(Item.kind, func.count()).group_by(Item.kind).order_by(func.count().desc())
        ):
            typer.echo(f"  {kind:<10} {n}")
        typer.echo("\nsources:")
        rows = s.execute(
            select(
                Source.key,
                select(func.count()).where(RawDocument.source_id == Source.id).scalar_subquery(),
                select(func.count()).where(Mention.source_id == Source.id).scalar_subquery(),
                Source.last_error,
            ).order_by(Source.key)
        )
        for key, docs, mentions, err in rows:
            flag = typer.style(" (last run failed)", fg="red") if err else ""
            typer.echo(f"  {key:<22} docs={docs:<6} mentions={mentions}{flag}")


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8000, reload: bool = False) -> None:
    """Run the web app."""
    import uvicorn

    uvicorn.run("dl.web.app:app", host=host, port=port, reload=reload)


@app.command()
def worker(interval_minutes: int = 60, verbose: bool = False) -> None:
    """Ingest every source on a fixed interval, forever."""
    from dl.pipeline.ingest import run

    _setup_logging(verbose)
    log = logging.getLogger("dl.worker")
    while True:
        started = time.monotonic()
        try:
            _print_run(run())
        except Exception:
            log.exception("ingest run failed")
        elapsed = time.monotonic() - started
        time.sleep(max(60.0, interval_minutes * 60 - elapsed))


if __name__ == "__main__":
    app()
