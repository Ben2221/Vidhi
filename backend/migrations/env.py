from __future__ import annotations

from alembic import context

from app.db import get_engine
from app.models import Base, UtcDateTime

target_metadata = Base.metadata


def render_item(kind, item, autogen_context):
    """Migrations must not import the application's own column type, which may change later."""
    return "sa.DateTime(timezone=True)" if kind == "type" and isinstance(item, UtcDateTime) else False


def run_migrations_offline() -> None:
    context.configure(url=str(get_engine().url), target_metadata=target_metadata, literal_binds=True,
                      render_as_batch=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = context.config.attributes.get("connection")
    if connection is not None:  # called programmatically from app.db.init_db
        _run(connection)
        return
    with get_engine().begin() as conn:
        _run(conn)


def _run(connection) -> None:
    # On SQLite some changes copy a table and drop the original. With foreign keys on, that drop would
    # delete every row that refers to it. The setting has no effect inside a transaction, so check it.
    sqlite = connection.dialect.name == "sqlite"
    enforced = sqlite and connection.exec_driver_sql("PRAGMA foreign_keys").scalar()
    if enforced:
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        if connection.exec_driver_sql("PRAGMA foreign_keys").scalar():
            raise RuntimeError("Could not switch off foreign keys; run migrations on a fresh connection")
    if connection.dialect.name == "postgresql":
        # Row-level security also binds the owner of the tables; migrations work on every firm's rows.
        connection.exec_driver_sql("SELECT set_config('app.system', 'on', false)")
    # render_as_batch: lets ALTER TABLE work on SQLite (dev/test) as well as PostgreSQL.
    context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True, compare_type=True,
                      render_item=render_item)
    with context.begin_transaction():
        context.run_migrations()
    if enforced:
        broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
        if broken:
            raise RuntimeError(f"Migration left {len(broken)} broken references. Restore the database from a backup")


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
