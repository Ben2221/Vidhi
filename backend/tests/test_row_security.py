"""PostgreSQL row-level security. The whole suite runs as a restricted role; these tests check the lock itself."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app import row_security
from app.db import bind_tenant, session_factory, system_session
from app.models import AuditEvent, Base, Matter

from .test_phase1_fixes import _matter

postgres = pytest.mark.skipif(not os.environ.get("VIDHI_TEST_DATABASE_URL"), reason="needs PostgreSQL")


def test_every_table_with_a_firm_is_accounted_for():
    with_tenant = {t.name for t in Base.metadata.tables.values() if "tenant_id" in t.columns}
    assert with_tenant == set(row_security.SCOPED) | set(row_security.UNSCOPED)


def test_role_names_are_checked():
    with pytest.raises(ValueError):
        row_security.grants("x; drop table users")


@postgres
def test_policies_exist_and_bind_the_application_role():
    assert row_security.enforced() is True
    with system_session() as db:
        on = set(db.scalars(text("SELECT relname FROM pg_class WHERE relrowsecurity AND relforcerowsecurity")))
    assert on == set(row_security.SCOPED) | set(row_security.SYSTEM_ONLY) | {"audit_events"}


@postgres
def test_a_query_without_a_filter_sees_one_firm_only(register):
    a, b = register(), register("other@chambers-b.in", "Chambers B")
    _matter(a, "A's matter"), _matter(b, "B's matter")
    firm_a = a.get("/api/auth/me").json()["tenant_id"]
    with session_factory()() as db:
        assert db.scalars(select(Matter.title)).all() == []  # no firm named: nothing at all
        bind_tenant(db, firm_a)
        assert db.scalars(select(Matter.title)).all() == ["A's matter"]
        db.commit()
        assert db.scalars(select(Matter.title)).all() == ["A's matter"]  # still bound in the next transaction
        assert db.execute(update(Matter).values(title="taken")).rowcount == 1
        db.rollback()
        firm_b = b.get("/api/auth/me").json()["tenant_id"]
        db.add(Matter(tenant_id=firm_b, title="planted", created_by=a.get("/api/auth/me").json()["id"]))
        with pytest.raises(DBAPIError):
            db.flush()
        db.rollback()
    with system_session() as db:
        assert len(db.scalars(select(Matter.title)).all()) == 2


@postgres
def test_audit_log_cannot_be_rewritten(register):
    register()
    with system_session() as db:
        assert db.query(AuditEvent).count()
        for sql in ("UPDATE audit_events SET action = 'x'", "DELETE FROM audit_events"):
            with pytest.raises(DBAPIError):
                db.execute(text(sql))
            db.rollback()


@postgres
def test_create_role_command_makes_a_restricted_role(owner_database, monkeypatch, capsys):
    from sqlalchemy import create_engine, make_url

    from app.db import get_engine

    role, password = f"vidhi_cli_{os.getpid()}", "p%40'ss:word-long-enough"
    monkeypatch.setenv("VIDHI_APP_DB_PASSWORD", "short")
    assert row_security.main(["create-role", role]) == 1
    monkeypatch.setenv("VIDHI_APP_DB_PASSWORD", password)
    try:
        assert row_security.main(["create-role", role]) == 0
        assert row_security.main(["create-role", role]) == 0  # safe to repeat on every deployment
        assert password not in capsys.readouterr().out
        with get_engine().connect() as c:
            flags = c.execute(text("SELECT rolsuper, rolbypassrls, rolcanlogin FROM pg_roles WHERE rolname = :r"), {"r": role}).one()
        assert tuple(flags) == (False, False, True)
        url = make_url(os.environ["VIDHI_TEST_DATABASE_URL"]).set(username=role, password=password)
        engine = create_engine(url)
        with engine.connect() as c:
            assert c.execute(text("SELECT count(*) FROM matters")).scalar() == 0
            with pytest.raises(DBAPIError):
                c.execute(text("DELETE FROM audit_events"))
        engine.dispose()
    finally:
        with get_engine().begin() as c:
            c.exec_driver_sql(f"DROP OWNED BY {role}")
            c.exec_driver_sql(f"DROP ROLE {role}")
