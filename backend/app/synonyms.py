"""Different words Indian lawyers use for one thing. Used for searching only, never shown as a statement of law.

Keep groups narrow: words that mean different things in law (bail and anticipatory bail, decree and order)
must stay apart. Groups hold single words, because the index holds single words.
"""

from __future__ import annotations

from functools import cache

GROUPS = [
    "cheque check", "dishonour dishonor bounce", "deliver supply dispatch despatch", "pay remit",
    "purchaser buyer vendee", "seller vendor supplier", "tenant lessee", "landlord lessor", "rent rental",
    "terminate termination rescind rescission end cancel", "hearing argument listed", "late delay overdue", "agreement contract", "advocate counsel lawyer vakil pleader",
    "adjourn adjournment postpone", "injunction restrain stay", "defect defective faulty", "loan lend borrow borrower",
    "evict eviction ejectment", "sign execute execution", "notice intimation", "reply response respond", "damages compensation",
    "accused offender", "complainant informant", "wife spouse", "husband spouse", "maintenance alimony", "will testament bequest",
    "arbitrator arbitral arbitration", "goods merchandise consignment", "reject rejection refuse refusal", "witness deponent",
    "salary wages wage", "dismiss dismissal", "employee workman", "mortgage hypothecation", "forge forged forgery fabricated",
    "vehicle car truck lorry", "hospital clinic", "injury hurt",
]


@cache
def _table() -> dict[str, frozenset[str]]:
    from .retrieval import stem

    table: dict[str, set[str]] = {}
    for group in GROUPS:
        stems = {stem(w) for w in group.split()}
        for s in stems:
            table.setdefault(s, set()).update(stems)
    return {k: frozenset(v) for k, v in table.items()}


def of(term: str) -> frozenset[str]:
    return _table().get(term, frozenset())
