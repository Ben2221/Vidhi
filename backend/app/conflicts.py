"""Finds names and contact details that a new enquiry shares with the firm's clients and with parties in its matters.

It compares spellings. It does not know about group companies, directors, relatives or a name written in another script,
so an empty result does not clear a conflict of interest. That remains the advocate's decision.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .deps import Ctx, accessible_matter_ids
from .models import Client, Intake, Matter, Party
from .scripts_text import canonical

_IGNORED = set("mr mrs ms miss dr shri sri smt kumari adv advocate prof m s the and co company pvt private ltd limited llp inc corp corporation "
               "pvtltd firm proprietor prop through".split())


def tokens(name: str) -> list[str]:
    words = re.findall(r"\w+", re.sub(r"\bm\s*/\s*s\b\.?", " ", canonical(name).lower()))
    return [w for w in words if w not in _IGNORED] or words


def likeness(a: str, b: str) -> str | None:
    """"same", "similar" or None."""
    x, y = tokens(a), tokens(b)
    if not x or not y:
        return None
    if sorted(x) == sorted(y) or "".join(x) == "".join(y):
        return "same"
    small, large = sorted((set(x), set(y)), key=len)
    if small <= large and max(map(len, small)) >= 4:
        return "similar"
    if len(x) == len(y) and any(p == q and len(p) > 2 for p, q in zip(x, y)) and all(
            p == q or (min(len(p), len(q)) == 1 and p[0] == q[0]) for p, q in zip(x, y)):
        return "similar"  # A. Kumar and Asha Kumar
    return "similar" if SequenceMatcher(None, " ".join(x), " ".join(y)).ratio() >= 0.87 else None


def visible_clients(db: Session, ctx: Ctx):
    """Clients of matters the user can open, and clients the user added or was given. Owners and admins see all."""
    stmt = select(Client).where(Client.tenant_id == ctx.tenant_id)
    ids = accessible_matter_ids(db, ctx)
    if ids is None:
        return stmt
    mine = or_(Intake.created_by == ctx.user_id, Intake.assigned_to == ctx.user_id)
    return stmt.where(or_(Client.created_by == ctx.user_id, Client.id.in_(select(Party.client_id).where(Party.matter_id.in_(ids), Party.client_id.is_not(None))),
                          Client.id.in_(select(Intake.client_id).where(mine, Intake.client_id.is_not(None)))))


def phone_key(phone: str | None) -> str:
    return re.sub(r"\D", "", phone or "")[-10:]


def check(db: Session, ctx: Ctx, client: str, others: list[str], email: str | None = None, phone: str | None = None) -> list[dict[str, Any]]:
    """`adverse` marks a possible conflict: the firm acts, or has acted, for the other side, or against the new client.

    Every client and matter of the firm is searched, including those this user cannot open. For those, the result says
    only that there is a match, not whose.
    """
    allowed = accessible_matter_ids(db, ctx)
    known = {c.id for c in db.scalars(visible_clients(db, ctx))}
    names = [("client", client), *(("other", o) for o in others if o.strip())]
    out: list[dict[str, Any]] = []

    def add(asked: str, how: str, adverse: bool, what: str, matter: Matter | None, found: str, hidden: bool = False) -> None:
        hidden = hidden or (matter is not None and allowed is not None and matter.id not in allowed)
        out.append({"name": asked, "match": how, "adverse": adverse, "relation": what,
                    "found": None if hidden else found, "matter_id": None if hidden or not matter else matter.id,
                    "matter_title": "In a matter you cannot open. Ask an owner or admin of the firm." if hidden else matter.title if matter else None})

    for c in db.scalars(select(Client).where(Client.tenant_id == ctx.tenant_id)):
        for side, name in names:
            if how := likeness(name, c.name):
                add(name, how, side == "other", "Client of the firm", None, c.name, c.id not in known)
        same_mail = email and c.email and email.strip().lower() == c.email.lower()
        same_phone = len(phone_key(phone)) == 10 and phone_key(phone) == phone_key(c.phone)
        if (same_mail or same_phone) and not likeness(client, c.name):
            add(client, "same", False, f"Client of the firm with the same {'e-mail address' if same_mail else 'telephone number'}", None, c.name, c.id not in known)
    for p, m in db.execute(select(Party, Matter).join(Matter, Matter.id == Party.matter_id).where(Party.tenant_id == ctx.tenant_id)):
        for side, name in names:
            if how := likeness(name, p.name):
                if p.client_id:
                    add(name, how, side == "other", "The firm's client in", m, p.name)
                else:
                    add(name, how, side == "client", f"{p.role or 'Party'} in", m, p.name)
    out.sort(key=lambda x: (not x["adverse"], x["match"] != "same"))
    return out
