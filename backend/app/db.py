from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings

_engine = None
_SessionLocal: sessionmaker | None = None


def get_engine():
    global _engine, _SessionLocal
    if _engine is None:
        url = get_settings().database_url
        kwargs: dict = {"pool_pre_ping": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        _engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):

            @event.listens_for(_engine, "connect")
            def _fk_on(dbapi_conn, _):  # enforce FKs on SQLite
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()

        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def session_factory() -> sessionmaker:
    get_engine()
    assert _SessionLocal is not None  # noqa: S101 - set by get_engine
    return _SessionLocal


# --- row-level security (PostgreSQL) -----------------------------------------------------------
#
# Tables that hold a firm's data have a policy that shows only rows of the firm named in the
# transaction setting app.tenant_id. A session that names no firm sees none of them. Workers and
# command-line tools, which serve every firm, must ask for that with system_session(). On SQLite these
# settings do nothing. Policies are created by migration; see app/row_security.py.


@event.listens_for(Session, "after_begin")
def _scope_transaction(session: Session, _transaction, connection) -> None:
    if connection.dialect.name == "postgresql":
        connection.execute(text("SELECT set_config('app.tenant_id', :t, true), set_config('app.system', :s, true)"),
                           {"t": session.info.get("tenant_id") or "", "s": "on" if session.info.get("system") else "off"})


def _scope(session: Session, tenant_id: str | None, system: bool) -> None:
    session.info["tenant_id"], session.info["system"] = tenant_id, system
    if session.in_transaction() and session.get_bind().dialect.name == "postgresql":
        _scope_transaction(session, None, session.connection())


def bind_tenant(session: Session, tenant_id: str) -> None:
    """From here on the session sees one firm's rows only."""
    _scope(session, tenant_id, False)


def system_session() -> Session:
    """A session for code that serves every firm. Never use it to answer a user's request."""
    session = session_factory()()
    _scope(session, None, True)
    return session


def get_db() -> Iterator[Session]:
    db = session_factory()()
    try:
        yield db
    finally:
        db.close()


MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


def alembic_config():
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    return cfg


def init_db() -> None:
    """Bring the schema to the latest migration (also creates a fresh database)."""
    from alembic import command
    from sqlalchemy import inspect

    engine = get_engine()
    insp = inspect(engine)
    if insp.has_table("tenants") and not insp.has_table("alembic_version"):
        raise RuntimeError(
            "Database has tables but no migration history (created before migrations existed). "
            "Back it up, verify it matches the baseline schema, then run `alembic stamp head` - or start a fresh database."
        )
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    if engine.dialect.name == "sqlite":
        engine.dispose()  # migrations switch foreign keys off on their connection; new ones switch them on


def reset_engine() -> None:
    """Used by tests to switch databases."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None
