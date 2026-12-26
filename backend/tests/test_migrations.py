"""Migrations must produce exactly the schema the models describe (no drift)."""

from __future__ import annotations


def test_migrations_match_models():
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.db import get_engine, init_db
    from app.models import Base

    def known(name, type_, parent):
        return name != "ix_authority_passages_term_list"  # PostgreSQL only, on an expression

    init_db()
    with get_engine().connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True, "include_name": known}), Base.metadata)
    assert diff == [], f"Models changed without a migration. Run: alembic revision --autogenerate -m '...'\n{diff}"


def test_init_db_is_idempotent():
    from app.db import init_db

    init_db()
    init_db()


def test_downgrade_and_upgrade_keep_rows(owner_database, register):
    """Copying a table on SQLite must not cascade to the rows that refer to it."""
    from alembic import command
    from sqlalchemy import text

    from app.db import alembic_config, get_engine, init_db

    api = register()
    parties = [{"name": "Acme", "role": "Plaintiff"}, {"name": "Zenith", "role": ""}]
    assert api.post("/api/matters", json={"title": "Acme v. Zenith", "parties": parties}).status_code == 201
    engine = get_engine()
    if engine.dialect.name == "sqlite":
        with engine.connect() as c:
            assert c.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1  # on again after the migrations at start-up
    cfg = alembic_config()
    with engine.begin() as c:
        cfg.attributes["connection"] = c
        command.downgrade(cfg, "a41f0c7d92be")
    init_db()
    with engine.connect() as c:
        for table in ("users", "memberships", "matters", "matter_access"):
            assert c.execute(text(f"select count(*) from {table}")).scalar() == 1
        rows = c.execute(text("select name, role from parties order by seq")).all()
        assert [{"name": n, "role": r} for n, r in rows] == parties


def test_alembic_command_line_commits(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config

    from app import db
    from app.config import get_settings

    monkeypatch.setenv("VIDHI_DATABASE_URL", f"sqlite:///{(tmp_path / 'cli.db').as_posix()}")
    get_settings.cache_clear()
    db.reset_engine()
    command.upgrade(Config(str(db.MIGRATIONS_DIR.parent / "alembic.ini")), "head")
    db.reset_engine()
    with db.get_engine().connect() as c:
        assert c.exec_driver_sql("select version_num from alembic_version").scalar()
