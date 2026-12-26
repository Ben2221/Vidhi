"""Grant or revoke platform admin rights (the shared legal corpus and source registry).

    python -m app.platform_admin grant admin@example.in
    python -m app.platform_admin revoke admin@example.in

Registration is open and does not verify e-mail addresses, so an address in
VIDHI_PLATFORM_ADMINS proves nothing about who registered it. An operator with access to the
server confirms the account here. Both the setting and this confirmation are required.
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .config import get_settings
from .db import session_factory
from .models import Membership, Tenant, User


def set_platform_admin(db: Session, user: User, granted: bool) -> None:
    user.platform_admin_confirmed = granted
    audit.record(db, tenant_id=None, actor_id=None, action=f"platform_admin.{'grant' if granted else 'revoke'}",
                 resource_type="user", resource_id=user.id, detail={"via": "command_line"})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.platform_admin", description="Grant or revoke platform admin rights.")
    ap.add_argument("action", choices=["grant", "revoke"])
    ap.add_argument("email")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = ap.parse_args(argv)
    email = args.email.strip().lower()

    db = session_factory()()
    try:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            print(f"No account with the address {email}. Register it first.", file=sys.stderr)
            return 1
        if args.action == "grant":
            if email not in get_settings().platform_admin_emails:
                print(f"{email} is not listed in VIDHI_PLATFORM_ADMINS. Add it there first.", file=sys.stderr)
                return 1
            firms = db.scalars(select(Tenant.name).join(Membership, Membership.tenant_id == Tenant.id)
                               .where(Membership.user_id == user.id)).all()
            print(f"Account: {user.name!a} <{email}>\nFirms: {', '.join(ascii(f) for f in firms) or 'none'}\n"
                  f"Registered: {user.created_at:%Y-%m-%d %H:%M} UTC")
            if not args.yes and input("Did the owner of this address create this account? Type yes to grant: ").strip() != "yes":
                print("Nothing changed.")
                return 1
        set_platform_admin(db, user, args.action == "grant")
        print(f"Platform admin rights {'granted to' if args.action == 'grant' else 'revoked from'} {email}.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
