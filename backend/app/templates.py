"""Document templates: Markdown with fields that Vidhi fills in.

    {{court}} {{case_number}} {{matter}} {{claimants}} {{defendants}} {{advocate}} {{firm}} {{today}}
    {{ask: Amount claimed}}        a detail the advocate supplies
    {{facts: what to cover}}       paragraphs written from approved facts (listed as they stand when there is no model)
    {{write: what to cover}}       paragraphs written from approved facts and chosen authorities
    {{dates}}                      table of the approved chronology

Anything that is not known becomes a visible "[TO FILL: ...]". The built-in templates give structure only. They name
no provision of law, and no advocate has reviewed them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

FIELD = re.compile(r"\{\{\s*(\w+)\s*(?::\s*([^{}]*?))?\s*\}\}")
SIMPLE = {"court", "case_number", "matter", "claimants", "defendants", "advocate", "firm", "today"}
GUIDED = {"ask", "facts", "write"}
BLOCKS = {"facts", "write", "dates"}

CLAIMANT_ROLES = ("plaintiff", "petitioner", "applicant", "claimant", "complainant", "appellant", "decree holder")
DEFENDANT_ROLES = ("defendant", "respondent", "accused", "opposite party", "opponent", "judgment debtor")


def side_of(role: str | None) -> str:
    words = (role or "").lower()
    if any(r in words for r in DEFENDANT_ROLES):
        return "defendant"
    return "claimant" if any(r in words for r in CLAIMANT_ROLES) else "other"


@dataclass(frozen=True)
class Template:
    kind: str
    name: str
    body: str
    id: str = ""  # empty for a built-in template

    @property
    def asks(self) -> list[str]:
        return list(dict.fromkeys(m.group(2) for m in FIELD.finditer(self.body) if m.group(1) == "ask"))


def problems(body: str) -> list[str]:
    out = []
    for m in FIELD.finditer(body):
        name, guide = m.group(1), m.group(2)
        if name not in SIMPLE | GUIDED | BLOCKS:
            out.append(f"Unknown field: {{{{{name}}}}}")
        elif name in GUIDED and not guide:
            out.append(f"{{{{{name}: ...}}}} needs a description after the colon")
        if name in BLOCKS:
            start, end = body.rfind("\n", 0, m.start()) + 1, body.find("\n", m.end())
            if body[start:end if end >= 0 else None].strip() != m.group(0):
                out.append(f"{{{{{name}}}}} must stand on a line of its own")
    rest = FIELD.sub("", body)
    if "{{" in rest or "}}" in rest:
        out.append("A field is not closed or is not written correctly")
    return list(dict.fromkeys(out))


_CAUSE_TITLE = """**IN THE {{court}}**

**Case no.:** {{case_number}}

**{{claimants}}** ... {{ask: How the first party is described, e.g. Plaintiff}}

versus

**{{defendants}}** ... {{ask: How the second party is described, e.g. Defendant}}
"""
_SIGNED = """
**Place:** {{ask: Place}}

**Date:** {{ask: Date of signing}}

{{advocate}}, {{firm}}
"""
_VERIFICATION = """
## Verification

{{ask: Verification clause in the form the court requires, naming who verifies and which paragraphs}}
"""

BUILT_IN = {t.kind: t for t in [
    Template("legal_notice", "Legal notice", """# LEGAL NOTICE

**Date:** {{ask: Date of the notice}}

**To:** {{ask: Name and address of the recipient}}

**On behalf of:** {{ask: Name and address of the client}}

**Subject:** {{ask: Subject}}

## Facts

{{facts: The relationship between the parties and the events that led to the claim, in order of time, from the client's side}}

## Breach and claim

{{write: What the recipient did or failed to do, and what the client is entitled to as a result}}

## Demand

{{ask: What the recipient must do, the amount if any, and by when}}

## Consequence

{{write: That the client will take the legal steps open to them if the demand is not met. Add no threat and no provision that is not in the sources}}
""" + _SIGNED),
    Template("reply_notice", "Reply to a legal notice", """# REPLY TO LEGAL NOTICE

**Date:** {{ask: Date of the reply}}

**To:** {{ask: Name and address of the sender of the notice}}

**On behalf of:** {{ask: Name and address of the client}}

**Reference:** {{ask: Date and reference of the notice being answered}}

## Reply to each allegation

{{write: Take the other side's allegations one by one. Say what is admitted, what is denied and what is not known, using only approved facts. Where the client's position is not in the sources, say that instructions are needed}}

## The client's version

{{facts: The events from the client's side, in order of time}}

## Position

{{write: Why the demand is not accepted, or to what extent it is}}
""" + _SIGNED),
    Template("petition", "Plaint or petition", _CAUSE_TITLE + """
# {{ask: Title of the pleading and the provision it is filed under}}

## Parties

{{write: Who the parties are and how they are connected with the dispute}}

## Facts

{{facts: All material facts in order of time, one fact to a paragraph}}

## Cause of action

{{write: When and how the right to sue arose, from the approved facts}}

## Jurisdiction, limitation and valuation

{{ask: Territorial and pecuniary jurisdiction}}

{{ask: How the claim is within limitation}}

{{ask: Valuation and court fee}}

## Grounds

{{write: The grounds for the relief, each tied to facts and, where chosen, to authorities}}

## Prayer

{{ask: Reliefs sought}}
""" + _SIGNED + _VERIFICATION),
    Template("written_statement", "Written statement", _CAUSE_TITLE + """
# WRITTEN STATEMENT

## Preliminary objections

{{write: Objections that the approved facts or chosen authorities support. If there are none, say that none were found}}

## Reply on merits

{{write: Take the claimant's allegations one by one. Say which are admitted, which are denied and which are not known. Do not leave an allegation unanswered; where the defendant's position is not in the sources, say that instructions are needed}}

## Additional facts

{{facts: The events from the defendant's side, in order of time}}

## Prayer

{{ask: What the court is asked to do}}
""" + _SIGNED + _VERIFICATION),
    Template("affidavit", "Affidavit", _CAUSE_TITLE + """
# AFFIDAVIT

I, {{ask: Name, age, parentage, occupation and address of the deponent}}, solemnly state as follows:

{{ask: How the deponent knows the facts}}

{{facts: The facts the deponent can state, in the first person, one to a paragraph, in order of time}}

**Deponent:** {{ask: Name of the deponent}}
""" + _VERIFICATION),
    Template("application", "Application", _CAUSE_TITLE + """
# {{ask: Title of the application and the provision it is filed under}}

## Background

{{facts: The facts needed to understand this application, briefly}}

## Why the relief is needed

{{write: The reasons for the relief, including urgency and prejudice where the approved facts show them}}

## Prayer

{{ask: Relief sought}}
""" + _SIGNED),
    Template("submissions", "Written submissions", _CAUSE_TITLE + """
# WRITTEN SUBMISSIONS

## Dates

{{dates}}

## Facts

{{facts: The facts that matter to the points in dispute}}

## Points for decision

{{write: The points the court has to decide}}

## Submissions

{{write: The argument on each point, with the facts and the chosen authorities that support it. State any authority or fact that goes against the argument}}

## Conclusion

{{ask: What the court is asked to hold}}
""" + _SIGNED),
    Template("memo", "Legal memorandum", """# MEMORANDUM

**Matter:** {{matter}}

**Prepared by:** {{advocate}}, {{today}}

## Question

{{ask: The question to be answered}}

## Facts

{{facts: The facts that bear on the question}}

## Analysis

{{write: The analysis, for and against, with the chosen authorities}}

## Risks and open points

{{write: Weak points, disputed facts and what still has to be found out}}
"""),
    Template("brief", "Case brief", """# CASE BRIEF

**Matter:** {{matter}}

**Court:** {{court}}

**Case no.:** {{case_number}}

**Parties:** {{claimants}} versus {{defendants}}

## Dates

{{dates}}

## Facts

{{facts: What the case is about, and what each side says}}

## Admitted and disputed

{{write: What is admitted and what is disputed, and by whom}}

## Strengths and weaknesses

{{write: The strongest and weakest points of each side on the approved facts}}

## Before the next hearing

{{write: What has to be proved, obtained or prepared}}
"""),
]}
