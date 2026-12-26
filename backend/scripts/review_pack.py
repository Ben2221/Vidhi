"""Word files in which an advocate checks what Vidhi applies: periods, templates and test questions.

    python scripts/review_pack.py [--out ../docs/review]

The contents are read from the code, and every example date is computed by the calculator itself, so the pack shows what
Vidhi does today. Make it again after a change. The output folder is not committed: returned copies name the reviewer.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.diary import RULES, Rule, compute  # noqa: E402
from app.templates import BUILT_IN, FIELD  # noqa: E402

BOX = "\u2610"
INK = RGBColor(0x1F, 0x3A, 0x5F)
WIDTH = 17.0  # cm between the margins

# Points the developers doubt. Questions, not findings.
QUESTIONS: dict[str, list[str]] = {
    "written_statement": [
        "Vidhi says the court may allow up to 90 days. We understand that decisions treat this limit as directory in suits that are not commercial. Should the text say so, and how?"],
    "written_statement_commercial": [
        "Vidhi shows only the 30-day date as the due date and 120 days as the outer limit. Is that the right emphasis?"],
    "appeal_high_court": [
        "Vidhi counts from the date of the decree. Where the judgment and the decree carry different dates, which date should the user enter?",
        "For a commercial dispute Vidhi only warns that s. 13 of the Commercial Courts Act gives 60 days. Should that be a rule of its own?"],
    "appeal_other_court": ["Does this rule need a warning about special or local laws that give another period?"],
    "review": ["Should there be a separate rule for a review in the Supreme Court?"],
    "arbitration_s34": [
        "Vidhi contradicts itself when the three months end on a closed day. The note says that section 4 of the Limitation Act applies to the three months, but the warning says that section 4 does not extend this "
        "period. We understand that My Preferred Transformation & Hospitality Pvt. Ltd. v. Faridabad Implements Pvt. Ltd., 2025 INSC 56, supports the note. Please confirm from the judgment. See the example that ends on a Sunday.",
        "Where a request under section 33 was made, time runs from its disposal. Vidhi does not mention this. Should it?"],
    "slp": [
        "Vidhi cites Order XXII Rule 2 of the Supreme Court Rules, 2013. We now believe that Order XXI governs civil petitions and Order XXII criminal ones. What is the right citation for each?",
        "Is any period different for criminal petitions, for example in a death-sentence case?",
        "Vidhi adds the days taken to obtain certified copies, and applies section 4 when the last day is closed. Is that right for a special leave petition?"],
    "cheque_notice": ["Vidhi counts from the day the payee received the return memo. Is that right where the bank gave the information earlier in another way?"],
    "cheque_complaint": [
        "Vidhi does not mention that a court may take a late complaint if sufficient cause is shown (proviso to section 142(1)(b)). Should it?",
        "What should the user enter if the notice was refused, returned unclaimed or never acknowledged?"],
}
MISSING = ["Commercial appeal, s. 13 Commercial Courts Act", "Appeal under s. 37 of the Arbitration Act", "Civil revision", "Criminal appeal and criminal revision", "Default bail",
           "Consumer case: reply and appeals", "Insolvency: appeal to the NCLAT", "Execution of a decree", "Setting aside an ex parte decree", "Bringing legal representatives on record",
           "Filing a suit: money, contract, property"]


# --- Word helpers --------------------------------------------------------------------------------------------------------------


def shade(cell, colour: str) -> None:
    s = OxmlElement("w:shd")
    for k, v in (("val", "clear"), ("color", "auto"), ("fill", colour)):
        s.set(qn(f"w:{k}"), v)
    cell._tc.get_or_add_tcPr().append(s)


def field(paragraph, code: str) -> None:
    for kind, text in (("begin", None), (None, code), ("end", None)):
        run = paragraph.add_run()
        e = OxmlElement("w:fldChar" if kind else "w:instrText")
        if kind:
            e.set(qn("w:fldCharType"), kind)
        else:
            e.text = text
        run._r.append(e)


def new(title: str, lead: str) -> Document:
    d = Document()
    s = d.sections[0]
    s.page_width, s.page_height = Cm(21), Cm(29.7)
    s.left_margin = s.right_margin = Cm(2)
    s.top_margin = s.bottom_margin = Cm(1.6)
    normal = d.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(10.5)
    normal.paragraph_format.space_after = Pt(6)
    for name, size in (("Title", 22), ("Heading 1", 15), ("Heading 2", 12)):
        st = d.styles[name]
        st.font.name, st.font.size, st.font.color.rgb = "Calibri", Pt(size), INK
        fonts = st.element.get_or_add_rPr().get_or_add_rFonts()
        for a in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn(f"w:{a}"), None)
    d.core_properties.title, d.core_properties.author = title, "Vidhi"
    p = s.footer.paragraphs[0]
    p.add_run(f"{title}, made {date.today():%d.%m.%Y}. Page ")
    field(p, "PAGE")
    d.add_paragraph(title, style="Title")
    d.add_paragraph(lead)
    return d


def table(d, rows: list[list[str]], widths: list[float], header: bool = True, label_column: bool = False):
    t = d.add_table(rows=0, cols=len(widths))
    t.style, t.alignment, t.autofit = "Table Grid", WD_TABLE_ALIGNMENT.CENTER, False
    for i, row in enumerate(rows):
        r = t.add_row()
        no_split = OxmlElement("w:cantSplit")
        r._tr.get_or_add_trPr().append(no_split)
        if header and i == 0:
            r._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for j, (cell, text) in enumerate(zip(r.cells, row)):
            cell.width = Cm(widths[j])
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.keep_with_next = header and i == 0  # a heading row stays with what follows
            run = p.add_run(text)
            run.font.size = Pt(9.5)
            if (header and i == 0) or (label_column and j == 0):
                run.bold = True
                shade(cell, "E8EDF3")
    d.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


def answer(d, checks: list[str], lines: int = 2) -> None:
    """A tick for each point, and room to write."""
    table(d, [["Please check", "Right", "Wrong", "Correction"], *[[c, BOX, BOX, ""] for c in checks]], [5.5, 1.3, 1.4, 8.8])
    room(d, "Anything else", lines)


def room(d, label: str, lines: int = 2) -> None:
    t = table(d, [[label + ":" + "\n" * lines]], [WIDTH], header=False)
    t.rows[0].cells[0].paragraphs[0].runs[0].font.color.rgb = RGBColor(0x55, 0x55, 0x55)


def signature(d) -> None:
    d.add_heading("Reviewer", 1)
    d.add_paragraph("Your name is shown inside Vidhi only if you agree. Otherwise it stays in our own records.")
    table(d, [["Name", ""], ["Enrolment number and State Bar Council", ""], ["Main courts and areas of practice", ""], ["Date", ""],
              ["May Vidhi show your name as the reviewer?", f"{BOX} Yes    {BOX} No"], ["Signature", "\n"]], [6.5, 10.5], header=False, label_column=True)


# --- 1. periods ----------------------------------------------------------------------------------------------------------------


def _dates(text: str) -> str:
    return re.sub(r"\b(\d{4})-(\d\d)-(\d\d)\b", r"\3.\2.\1", text)


def _find(rule: Rule, start: date, want) -> date:
    return next(d for n in range(400) if want(compute(rule.key, d := start + timedelta(days=n)).due_date))


def examples(rule: Rule) -> list[list[str]]:
    begin = date(2026, 1, 5)
    cases = [("Ordinary", _find(rule, begin, lambda x: x.weekday() < 5), 0), ("Ends on a Sunday", _find(rule, begin, lambda x: x.weekday() == 6), 0)]
    if any(s.unit == "months" for s in rule.steps):
        cases.append(("End of a month", date(2026, 11, 30) if rule.key == "arbitration_s34" else date(2026, 1, 15), 0))
    if rule.limitation_act:
        cases.append(("12 days to obtain certified copies", cases[0][1], 12))
    rows = [["Example", "Start date", "Due", "Latest or reopening", "What Vidhi adds"]]
    for name, start, excluded in cases:
        c = compute(rule.key, start, excluded, holidays_known=True)
        last = f"Latest {c.outer_date:%d.%m.%Y}" if c.outer_date else f"Reopens {c.reopens_on:%d.%m.%Y}" if c.reopens_on else ""
        said = [w for w in c.warnings if w != rule.caution]
        rows.append([name, f"{start:%a %d.%m.%Y}", f"{c.due_date:%a %d.%m.%Y}", last, _dates(" ".join(said))])
    return rows


def deadlines() -> Document:
    d = new("Review 1: periods and deadlines",
            f"Vidhi is software for advocates. It works out {len(RULES)} periods from a start date that the user enters. No advocate has checked them yet, and Vidhi says so beside every date. "
            "A wrong period here could cost a client a case, so this is the most important of the three reviews.")
    d.add_heading("How to do this", 1)
    for x in ("For each period, compare what Vidhi applies with the current text of the law, then tick Right or Wrong. Please do not rely on our wording: we are not lawyers.",
              "The example dates come from the software itself. Work out one or two by hand.",
              "Under some periods we ask about a point that we doubt. If the answer depends on the court or is unsettled, say so.",
              "If you did not check something, leave both boxes empty. An empty box counts as not reviewed."):
        d.add_paragraph(x, style="List Bullet")
    d.add_heading("Rules that apply to every period", 1)
    table(d, [["What Vidhi does", "Right", "Wrong", "Correction"],
              ["The start day is not counted (Limitation Act s. 12(1), General Clauses Act s. 9).", BOX, BOX, ""],
              ["One month runs to the same date of the next month, or to its last day if that date does not exist.", BOX, BOX, ""],
              ["Days taken to obtain certified copies are added only where the Limitation Act sets the period (s. 12(2)). The user enters the number.", BOX, BOX, ""],
              ["If such a period ends on a day when the court is closed, filing on the day it reopens is in time (s. 4). For other periods Vidhi warns the user to file before the closed day.", BOX, BOX, ""],
              ["Sundays count as closed, as do the holidays the firm has entered for that court. A Saturday only brings a warning.", BOX, BOX, ""]], [8.6, 1.3, 1.4, 5.7])
    for n, r in enumerate(RULES, 1):
        h = d.add_heading(f"{n}. {r.label}", 1)
        h.paragraph_format.page_break_before = True
        notes = " ".join(x for x in (r.caution, r.note) if x)
        table(d, [["Source given", r.authority], ["Counted from", r.trigger], ["Period", "; then ".join(s.label for s in r.steps)],
                  ["Extension", r.outer_note or "None mentioned"],
                  ["Limitation Act ss. 4 and 12", "Applied" if r.limitation_act else "Not applied"], ["Note shown to the user", notes or "None"]], [4.5, 12.5], header=False, label_column=True)
        d.add_heading("Examples computed by Vidhi", 2)
        table(d, examples(r), [3.0, 2.9, 2.9, 3.2, 5.0])
        d.add_heading("Our questions", 2)
        for q in QUESTIONS[r.key]:
            d.add_paragraph(q, style="List Bullet")
        room(d, "Your answer", 2)
        d.add_heading("Your check", 2)
        answer(d, ["Source given", "Counted from", "Length of the period", "Extension", "Sections 4 and 12", "Note shown to the user", "Example dates"], 1)
    h = d.add_heading("What is missing", 1)
    h.paragraph_format.page_break_before = True
    d.add_paragraph("Which periods should Vidhi add first? Number the most useful ones 1 to 5, and add others that you need often. Please give the provision.")
    table(d, [["Period", "Priority", "Provision and period"], *[[m, "", ""] for m in MISSING], *[["", "", ""]] * 4], [7.5, 1.8, 7.7])
    signature(d)
    return d


# --- 2. templates ----------------------------------------------------------------------------------------------------------------

KNOWN = {"court": "Court", "case_number": "Case number", "matter": "Name of the matter", "claimants": "Names on the claimant's side", "defendants": "Names on the defendant's side",
         "advocate": "Advocate", "firm": "Firm", "today": "Today's date"}


def readable(m: re.Match) -> str:
    name, guide = m.group(1), m.group(2)
    return {"ask": f"[You fill in: {guide}]", "facts": f"[Vidhi writes from approved facts: {guide}]", "write": f"[Vidhi writes from approved facts and chosen authorities: {guide}]",
            "dates": "[Table of the approved dates and events]"}.get(name) or f"[{KNOWN[name]}]"


def templates() -> Document:
    d = new("Review 2: document templates",
            f"Vidhi drafts from {len(BUILT_IN)} built-in templates. They set the order of the parts and what each part should cover. No advocate has checked them. "
            "A draft always needs an advocate's approval inside Vidhi before it can be marked as approved.")
    d.add_heading("How to do this", 1)
    for x in ("Read each template as the skeleton of a document, not as finished text. Is a part missing, in the wrong place or unnecessary?",
              "Text in square brackets shows who supplies the content. Some of it you fill in; Vidhi writes the rest, only from facts that an advocate has approved and authorities that an advocate has chosen.",
              "The templates name no provision of law on purpose. Tell us if a document needs a fixed clause, and give its wording.",
              "Practice differs between courts. Say which court your answer is for.",
              "Do not send us a client's document as an example. Blank forms are welcome."):
        d.add_paragraph(x, style="List Bullet")
    for n, t in enumerate(BUILT_IN.values(), 1):
        h = d.add_heading(f"{n}. {t.name}", 1)
        h.paragraph_format.page_break_before = True
        for line in filter(None, (x.strip() for x in t.body.splitlines())):
            text = FIELD.sub(readable, line).replace("**", "")
            level = len(text) - len(text.lstrip("#"))
            p = d.add_paragraph()
            p.paragraph_format.left_indent, p.paragraph_format.space_after = Cm(0.6), Pt(3)
            for part in re.split(r"(\[[^\]]*\])", text.lstrip("# ")):
                run = p.add_run(part)
                run.bold = bool(level)
                if part.startswith("["):
                    run.italic, run.font.color.rgb = True, RGBColor(0x55, 0x55, 0x55)
        d.add_heading("Your check", 2)
        table(d, [["Could you use this structure?", f"{BOX} As it is    {BOX} With the changes below    {BOX} No"], ["Court or courts your answer is for", ""]], [6.0, 11.0], header=False, label_column=True)
        answer(d, ["The parts and their order", "Nothing necessary is missing", "Nothing is unnecessary", "How the parties are described and the signature block"], 1)
    signature(d)
    return d


# --- 3. questions ----------------------------------------------------------------------------------------------------------------


def questions(files: list[Path]) -> Document:
    sets = [json.loads(f.read_text(encoding="utf-8")) for f in files]
    total = sum(len(s["cases"]) for s in sets)
    d = new("Review 3: test questions",
            f"We test Vidhi with {total} questions on two invented case files. For each question we recorded which passage answers it, or that the file has no answer. "
            "If our record is wrong, the test rewards wrong answers. Everything in these files is invented.")
    d.add_heading("How to do this", 1)
    for x in ("Read the case file at the end of each part first. It takes a few pages.",
              "For each question, tick Right if the passage we name is what an advocate would rely on. Tick Wrong if it does not answer the question, or if another passage matters as much, and name that passage.",
              "At the end, write questions you would really ask about a file. These help us most."):
        d.add_paragraph(x, style="List Bullet")
    for n, s in enumerate(sets, 1):
        h = d.add_heading(f"Part {n}: {s['name'].split(' (')[0].removeprefix('Sample - ').capitalize()}", 1)
        h.paragraph_format.page_break_before = True
        rows = [["", "Question", "Passage that answers it", "Right", "Wrong", "Correction"]]
        for i, c in enumerate(s["cases"], 1):
            where = "\n".join(f"{r['doc'].replace('_', ' ')}, page {r['page']}: \u201c{' '.join(r['contains'].split())}\u201d" for r in c.get("relevant", []))
            rows.append([str(i), c["question"], where or "The file does not say", BOX, BOX, ""])
        table(d, rows, [0.9, 5.0, 5.2, 1.3, 1.5, 3.1])
        d.add_heading(f"Case file for part {n}", 2)
        for doc in s["documents"]:
            for p, text in enumerate(doc["pages"], 1):
                table(d, [[f"{doc['id'].replace('_', ' ').capitalize()}, page {p}"], [text]], [WIDTH])
    h = d.add_heading("Questions you would ask", 1)
    h.paragraph_format.page_break_before = True
    d.add_paragraph("Use either invented file. Include some questions that the file cannot answer, and some where the two sides disagree.")
    table(d, [["Question", "Document and page that answers it, or \u201cnot in the file\u201d"], *[["\n", ""]] * 12], [9.0, 8.0])
    signature(d)
    return d


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=BACKEND.parent / "docs" / "review")
    out = ap.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    unknown = {r.key for r in RULES} ^ set(QUESTIONS)
    if unknown:
        raise SystemExit(f"QUESTIONS does not match the rules: {sorted(unknown)}")
    for name, doc in (("1-periods-and-deadlines", deadlines()), ("2-document-templates", templates()),
                      ("3-test-questions", questions([BACKEND / "evals" / "sample_benchmark.json", BACKEND / "evals" / "yarn_benchmark.json"]))):
        path = out / f"{name}.docx"
        doc.save(path)
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
