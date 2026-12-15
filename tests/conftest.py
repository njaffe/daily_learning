"""Database fixture: a throwaway `dl_test` database next to the dev one, migrated to head.

Tests marked `db` are skipped when Postgres isn't reachable (start it: `docker compose up -d db`).
"""

import os

import pytest
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.orm import Session

from dl.settings import PROJECT_ROOT, get_settings


def _test_url() -> str:
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    return (
        make_url(get_settings().database_url)
        .set(database="dl_test")
        .render_as_string(hide_password=False)
    )


@pytest.fixture(scope="session")
def db_engine():
    url = make_url(_test_url())
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Postgres not reachable for db tests: {exc.__class__.__name__}")
    finally:
        admin.dispose()

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
    get_settings.cache_clear()
    try:
        command.upgrade(cfg, "head")
    finally:
        os.environ.pop("DATABASE_URL")
        get_settings.cache_clear()

    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def session(db_engine):
    """Each test runs in a transaction that's rolled back afterwards."""
    conn = db_engine.connect()
    trans = conn.begin()
    sess = Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
    yield sess
    sess.close()
    trans.rollback()
    conn.close()
