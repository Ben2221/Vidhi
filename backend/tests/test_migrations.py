"""Migrations must produce exactly the schema the models describe (no drift)."""

from __future__ import annotations


def test_migrations_match_models():
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.db import get_engine, init_db
    from app.models import Base

    init_db()
    with get_engine().connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    assert diff == [], f"Models changed without a migration. Run: alembic revision --autogenerate -m '...'\n{diff}"


def test_init_db_is_idempotent():
    from app.db import init_db

    init_db()
    init_db()
