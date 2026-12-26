"""Court diary: limitation/deadline arithmetic, next-hearing extraction from orders, iCalendar export.

Everything here is deterministic. Computed deadlines and scanned hearing dates are
suggestions with their working shown; a lawyer confirms them before they reach the board.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from .ai.dates import find_dates, sentence_around

# --- Limitation and procedural periods ---------------------------------------------------


@dataclass(frozen=True)
class Step:
    n: int
    unit: str  # days | months
    label: str


@dataclass(frozen=True)
class Rule:
    key: str
    label: str
    authority: str
    trigger: str  # what the start date is
    steps: tuple[Step, ...]
    limitation_act: bool  # period prescribed by the Limitation Act, 1963 (ss. 4 and 12 apply)
    outer: Step | None = None  # last date the court may allow, counted on from the primary due date
    outer_note: str = ""
    note: str = ""
    caution: str = ""  # shown as a warning with every computed date


_COMMERCIAL_APPEAL = ("If this is a commercial dispute under the Commercial Courts Act, 2015, do not use this rule: s. 13 of "
                      "that Act gives 60 days from the judgment or order.")

RULES: tuple[Rule, ...] = (
    Rule("written_statement", "Written statement (civil suit)", "CPC Order VIII Rule 1",
         "Date summons was served on the defendant", (Step(30, "days", "30 days from service"),), False,
         outer=Step(60, "days", "extendable to 90 days from service"),
         outer_note="Court may allow up to 90 days from service, for reasons recorded in writing."),
    Rule("written_statement_commercial", "Written statement (commercial suit)",
         "CPC Order VIII Rule 1, as amended by the Commercial Courts Act, 2015",
         "Date summons was served on the defendant", (Step(30, "days", "30 days from service"),), False,
         outer=Step(90, "days", "outer limit 120 days from service"),
         outer_note="Court may allow up to 120 days from service, on costs. After that the right to file is forfeited."),
    Rule("appeal_high_court", "First appeal from a decree, to the High Court", "Limitation Act, 1963, Art. 116(a)",
         "Date of the decree", (Step(90, "days", "90 days from the decree"),), True,
         caution=_COMMERCIAL_APPEAL),
    Rule("appeal_other_court", "First appeal from a decree, to any other court", "Limitation Act, 1963, Art. 116(b)",
         "Date of the decree", (Step(30, "days", "30 days from the decree"),), True,
         caution=_COMMERCIAL_APPEAL),
    Rule("review", "Review of a judgment (court other than the Supreme Court)", "Limitation Act, 1963, Art. 124",
         "Date of the decree or order", (Step(30, "days", "30 days from the decree or order"),), True),
    Rule("arbitration_s34", "Petition to set aside an arbitral award", "Arbitration and Conciliation Act, 1996, s. 34(3)",
         "Date the award was received", (Step(3, "months", "3 months from receipt of the award"),), False,
         outer=Step(30, "days", "a further 30 days on sufficient cause"),
         outer_note="The court may condone up to 30 further days for sufficient cause, but not thereafter.",
         note="Section 4 of the Limitation Act applies to the 3-month period only, not to the 30-day extension."),
    Rule("slp", "Special leave petition to the Supreme Court", "Supreme Court Rules, 2013, Order XXII Rule 2",
         "Date of the judgment or order", (Step(90, "days", "90 days from the judgment or order"),), True,
         note="If a certificate of fitness was refused by the High Court, the period is 60 days from that refusal."),
    Rule("cheque_notice", "Cheque dishonour: demand notice", "Negotiable Instruments Act, 1881, s. 138 proviso (b)",
         "Date the payee received the bank's return memo", (Step(30, "days", "30 days from receipt of the return memo"),), False),
    Rule("cheque_complaint", "Cheque dishonour: complaint", "Negotiable Instruments Act, 1881, ss. 138(c) and 142(1)(b)",
         "Date the drawer received the demand notice",
         (Step(15, "days", "15 days for the drawer to pay"), Step(1, "days", "cause of action arises the next day"),
          Step(1, "months", "complaint within one month of the cause of action")), False,
         note="Counting follows Saketh India Ltd. v. India Securities Ltd. (1999) 3 SCC 1: the day the cause of action arises is excluded."),
)
# Set to the reviewing advocate's name and date once the table above has been checked by one.
RULES_REVIEWED_BY: str | None = None
RULES_BY_KEY = {r.key: r for r in RULES}

DISCLAIMER = ("Computed by Vidhi from the start date you entered. Check the period, the start date and any "
              "exclusions against the statute and the court's holiday list before relying on it.")
if RULES_REVIEWED_BY is None:
    DISCLAIMER += " Vidhi's table of periods has not yet been reviewed by an advocate."


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _apply(d: date, s: Step) -> date:
    return d + timedelta(days=s.n) if s.unit == "days" else add_months(d, s.n)


Closed = Callable[[date], "str | None"]  # returns why the court is closed that day, or None if open


def sundays_only(d: date) -> str | None:
    return "Sunday" if d.weekday() == 6 else None


@dataclass
class Computation:
    rule: Rule
    trigger_date: date
    excluded_days: int
    due_date: date
    outer_date: date | None
    reopens_on: date | None = None  # s. 4: the day the court reopens, when the period ends on a closed day
    lines: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def basis(self) -> str:
        return "\n".join([*self.lines, *(f"Check: {w}" for w in self.warnings), DISCLAIMER])

    def as_dict(self) -> dict:
        iso = lambda d: d.isoformat() if d else None  # noqa: E731
        return {
            "rule": self.rule.key, "label": self.rule.label, "authority": self.rule.authority,
            "trigger_date": iso(self.trigger_date), "excluded_days": self.excluded_days,
            "due_date": iso(self.due_date), "outer_date": iso(self.outer_date), "reopens_on": iso(self.reopens_on),
            "steps": self.lines, "warnings": self.warnings, "disclaimer": DISCLAIMER,
        }


def next_open_day(d: date, closed: Closed, limit: int = 90) -> date:
    for _ in range(limit):
        d += timedelta(days=1)
        if not closed(d):
            return d
    raise ValueError("No open court day found within 90 days; check the holiday list")


def compute(rule_key: str, trigger: date, excluded_days: int = 0, closed: Closed | None = None,
            holidays_known: bool = False) -> Computation:
    """Work out a deadline. The start day itself is excluded (Limitation Act s. 12(1) / General Clauses Act s. 9).

    `closed` says which days the court is shut (Sundays and the chambers' holiday list for that court).
    """
    rule = RULES_BY_KEY.get(rule_key)
    if rule is None:
        raise KeyError(rule_key)
    if excluded_days < 0:
        raise ValueError("excluded_days cannot be negative")
    closed = closed or sundays_only
    lines = [f"{rule.label}: {rule.authority}.", f"Start: {rule.trigger}, {trigger.isoformat()} (that day is not counted)."]
    d = trigger
    for s in rule.steps:
        d = _apply(d, s)
        lines.append(f"+ {s.label}: {d.isoformat()}")
    warnings: list[str] = [rule.caution] if rule.caution else []
    if excluded_days:
        if rule.limitation_act:
            d = d + timedelta(days=excluded_days)
            lines.append(f"+ {excluded_days} days excluded (time to obtain certified copies, Limitation Act s. 12(2)): "
                         f"{d.isoformat()}")
        else:
            warnings.append("Excluded days were not added: this period is not prescribed by the Limitation Act, "
                            "so s. 12 does not apply to it.")
    lines.append(f"Due: {d.isoformat()} ({d.strftime('%A')}).")

    reopens = None
    reason = closed(d)
    if reason and rule.limitation_act:
        reopens = next_open_day(d, closed)
        lines.append(f"The court is closed on {d.isoformat()} ({reason}). Under s. 4 of the Limitation Act, filing on "
                     f"the day it reopens, {reopens.isoformat()} ({reopens.strftime('%A')}), is in time.")
        warnings.append(f"Do not plan on s. 4: aim to file on or before the last working day before {d.isoformat()}.")
    elif reason:
        warnings.append(f"The court is closed on the due date {d.isoformat()} ({reason}). Section 4 of the Limitation Act "
                        "does not extend this period: file before it.")
    elif d.weekday() == 5:
        warnings.append(f"The due date {d.isoformat()} is a Saturday. Check whether the court and registry sit that day.")

    outer = None
    if rule.outer:
        outer = _apply(d, rule.outer)
        lines.append(f"Outer limit ({rule.outer.label}): {outer.isoformat()}. {rule.outer_note}")
        if r := closed(outer):
            warnings.append(f"The outer limit {outer.isoformat()} falls on a closed day ({r}). It is not extended: act before it.")
    if rule.note:
        lines.append(rule.note)
    if not holidays_known:
        warnings.append("No court holidays are on file for this court, so only Sundays were treated as closed.")
    return Computation(rule, trigger, excluded_days, d, outer, reopens, lines, warnings)


# --- Next hearing dates in orders ----------------------------------------------------------

# Phrases court orders use to fix the next date. The date must follow the phrase closely.
_CUE = re.compile(
    r"\b(?:next\s+date(?:\s+of\s+hearing)?|n\.?d\.?o\.?h\.?|"
    r"(?:re-?)?list(?:ed)?(?:\s+(?:the\s+)?(?:matter|case|suit|petition|appeal|application))?(?:\s+(?:again|before\s+[^.;\n]{1,60}?))?"
    r"(?:\s+for\s+(?P<p1>[a-z][a-z ,/-]{2,60}?))?\s+on|"
    r"re-?notif(?:y|ied)(?:\s+(?:the\s+)?matter)?(?:\s+for\s+(?P<p2>[a-z][a-z ,/-]{2,60}?))?\s+on|"
    r"adjourned\s+(?:to|till)|stands?\s+over\s+to|"
    r"put\s+up(?:\s+for\s+(?P<p3>[a-z][a-z ,/-]{2,60}?))?\s+on|fixed\s+for\s+(?P<p4>[a-z][a-z ,/-]{2,60}?)\s+on|"
    r"to\s+come\s+up(?:\s+for\s+(?P<p5>[a-z][a-z ,/-]{2,60}?))?\s+on)"
    r"[\s:,-]*$",
    re.I,
)
_LOOKBACK = 120


@dataclass
class HearingHit:
    date_iso: str
    date_text: str
    purpose: str | None
    quote: str


def scan_hearings(text: str) -> list[HearingHit]:
    out: list[HearingHit] = []
    seen: set[str] = set()
    flat = re.sub(r"\s+", " ", text)
    for h in find_dates(flat):
        if not h.iso or h.iso in seen:
            continue
        before = flat[max(0, h.start - _LOOKBACK) : h.start]
        m = _CUE.search(before)
        if not m:
            continue
        purpose = next((m.group(g) for g in ("p1", "p2", "p3", "p4", "p5") if m.group(g)), None)
        seen.add(h.iso)
        out.append(HearingHit(h.iso, h.text, purpose.strip(" ,-") if purpose else None, sentence_around(flat, h.start, h.end)))
    return out


# --- iCalendar --------------------------------------------------------------------------


def _ics_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")


def _fold(line: str) -> str:
    # RFC 5545: lines over 75 octets are folded with CRLF + space.
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > (75 if not parts else 74):
            parts.append(cur.decode("utf-8"))
            cur = b""
        cur += b
    parts.append(cur.decode("utf-8"))
    return "\r\n ".join(parts)


def to_ics(items: list[dict], now: datetime | None = None) -> str:
    """items: {uid, date (ISO), summary, description}. All-day events."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Vidhi//Court diary//EN", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:Vidhi court diary"]
    for it in items:
        d = date.fromisoformat(it["date"])
        lines += [
            "BEGIN:VEVENT",
            f"UID:{it['uid']}@vidhi",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{d.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{(d + timedelta(days=1)).strftime('%Y%m%d')}",
            f"SUMMARY:{_ics_escape(it['summary'])}",
            f"DESCRIPTION:{_ics_escape(it.get('description') or '')}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"
