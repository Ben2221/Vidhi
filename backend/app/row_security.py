"""PostgreSQL row-level security: a second lock behind the tenant filters in every query.

Policies apply to ordinary roles only. PostgreSQL ignores them for superusers and roles with BYPASSRLS,
so the API and the worker must connect as a role that is neither. Create it once, as the owner:

    python -m app.row_security create-role vidhi_app      (reads the password from VIDHI_APP_DB_PASSWORD)

Sign-in tables (users, sessions, memberships, invitations, tenants) and the shared legal corpus are
outside these policies: they are read before a firm is known, or belong to no firm.
"""

from __future__ import annotations

import argparse
import os
import re
import sys

from sqlalchemy import text

from .db import get_engine

# Tables that hold a firm's data. A test checks that every model with a tenant_id is listed here or below.
SCOPED = ["matters", "matter_access", "documents", "document_pages", "document_passages", "conversations", "facts", "evidence_links", "findings", "matter_events", "tasks", "court_holidays",
          "ai_executions", "ai_usage", "jobs", "drafts", "draft_versions", "draft_templates",
          "clients", "parties", "matter_notes", "intakes", "court_orders", "court_watches", "notifications", "plans", "plan_steps"]
UNSCOPED = ["memberships", "user_sessions", "invitations", "audit_events"]  # audit_events has its own policy
SYSTEM_ONLY = ["audit_seals", "audit_sealed_events"]  # digests; only the worker and operators' commands need them

RULE = "(tenant_id = current_setting('app.tenant_id', true) OR current_setting('app.system', true) = 'on')"


def enable(table: str) -> list[str]:
    return [f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY", f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
            f"CREATE POLICY firm_only ON {table} USING {RULE} WITH CHECK {RULE}"]


def disable(table: str) -> list[str]:
    return [f"DROP POLICY IF EXISTS firm_only ON {table}", f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY",
            f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"]


def enable_system_only(table: str) -> list[str]:
    rule = "(current_setting('app.system', true) = 'on')"
    return [f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY", f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
            f"CREATE POLICY firm_only ON {table} USING {rule} WITH CHECK {rule}"]


def enforced() -> bool | None:
    """Whether policies bind the current database role. None on databases without them."""
    engine = get_engine()
    if engine.dialect.name != "postgresql":
        return None
    with engine.connect() as c:
        return not c.execute(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")).scalar()


def grants(role: str) -> list[str]:
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", role):
        raise ValueError("Use lower-case letters, digits and underscores for the role name")
    return [f"GRANT USAGE ON SCHEMA public TO {role}",
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}",
            f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role}",
            f"REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM {role}",
            f"REVOKE UPDATE, DELETE ON audit_events, audit_seals, audit_sealed_events FROM {role}"]  # the application can add to the log, not rewrite it


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.row_security", description="Set up the restricted database role.")
    ap.add_argument("action", choices=["create-role", "check"])
    ap.add_argument("role", nargs="?", default="vidhi_app")
    args = ap.parse_args(argv)
    if args.action == "check":
        state = enforced()
        print({True: "Row-level security applies to this database role.", None: "This database has no row-level security.",
               False: "This role bypasses row-level security. Connect as a restricted role."}[state])
        return 0 if state else 1
    statements = grants(args.role)
    password = os.environ.get("VIDHI_APP_DB_PASSWORD", "")
    if len(password) < 16:
        print("Set VIDHI_APP_DB_PASSWORD to at least 16 characters.", file=sys.stderr)
        return 1
    with get_engine().begin() as c:
        exists = c.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": args.role}).scalar()
        quoted = "'" + password.replace("'", "''") + "'"
        c.exec_driver_sql(f"{'ALTER' if exists else 'CREATE'} ROLE {args.role} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE "
                          f"PASSWORD {quoted}".replace("%", "%%"))
        for sql in statements:
            c.exec_driver_sql(sql)
    print(f"Role {args.role} is ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
