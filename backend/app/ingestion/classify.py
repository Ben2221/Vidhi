"""Deterministic document classification and metadata extraction.

Cheap rules run on every document. Results are suggestions: the lawyer confirms or corrects them
(`doc_type_confirmed`). Unknown stays unknown - nothing is silently inferred.
"""

from __future__ import annotations

import re

DOC_TYPES: list[tuple[str, list[str]]] = [
    ("judgment_or_order", [r"\bjudgment\b", r"\border\b.*\bdated\b", r"\bhon'?ble\b", r"\bcoram\b", r"\bpronounced\b"]),
    ("plaint_or_petition", [r"\bplaint\b", r"\bpetition(er)?\b", r"\bprayer\b", r"\bmost respectfully\b"]),
    ("written_statement_or_reply", [r"\bwritten statement\b", r"\breply\b", r"\bcounter[- ]affidavit\b"]),
    ("affidavit", [r"\baffidavit\b", r"\bdeponent\b", r"\bsolemnly affirm\b", r"\bverification\b"]),
    ("contract_or_agreement", [r"\bagreement\b", r"\bwhereas\b", r"\bparty of the first part\b", r"\bin witness whereof\b"]),
    ("notice_or_letter", [r"\blegal notice\b", r"\bdear sir\b", r"\bnotice\b", r"\byours (faithfully|sincerely)\b"]),
    ("fir_or_police_record", [r"\bfirst information report\b", r"\bF\.?I\.?R\b", r"\bpolice station\b", r"\bunder section\b"]),
    ("evidence_or_exhibit", [r"\bexhibit\b", r"\bannexure\b", r"\bmarked as\b"]),
]

CASE_NO = re.compile(
    r"\b((?:W\.?P\.?|C\.?S\.?|O\.?S\.?|CRL\.?\s?A|C\.?A\.?|S\.?L\.?P\.?|CS|OS|WP|SLP|CRL\.?M\.?C|ARB\.?P|O\.?A\.?)"
    r"(?:\s*\([A-Za-z.]{1,12}\))?\s*(?:No\.?)?\s*\d{1,6}\s*(?:/|of)\s*\d{2,4})",
    re.IGNORECASE,
)
COURT = re.compile(
    r"\b(Supreme Court of India|High Court of [A-Z][A-Za-z ]+?|[A-Z][a-z]+ High Court|"
    r"(?:District|Sessions|Civil|Family|Commercial) Court[^\n,.]{0,40}|[A-Z][A-Za-z ]+ Tribunal)\b"
)


def classify(text: str) -> tuple[str, dict]:
    sample = text[:20000].lower()
    scores = {}
    for doc_type, patterns in DOC_TYPES:
        scores[doc_type] = sum(len(re.findall(p, sample, re.IGNORECASE)) for p in patterns)
    best = max(scores, key=lambda k: scores[k]) if scores else "unclassified"
    doc_type = best if scores.get(best, 0) >= 2 else "unclassified"
    head = text[:20000]
    meta = {
        "case_numbers": sorted({m.group(1).strip() for m in CASE_NO.finditer(head)})[:10],
        "courts": sorted({m.group(1).strip() for m in COURT.finditer(head)})[:10],
        "classification_scores": {k: v for k, v in scores.items() if v},
        "classifier": "rules/0.1",
    }
    return doc_type, meta
