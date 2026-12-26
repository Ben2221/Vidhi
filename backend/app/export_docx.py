"""Render a draft's markdown (the subset Vidhi produces) to a Word document."""

from __future__ import annotations

import io
import re

from docx import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

_INLINE = re.compile(r"(\*\*[^*]+\*\*|(?<!\w)_[^_]+_(?!\w))")  # the underscores in a file name are not italics
_NEW_BLOCK = re.compile(r"^(#{1,3}\s|\||>|\s*[-*]\s|\d+\.\s)")


def _add_inline(paragraph, text: str) -> None:
    pos = 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            paragraph.add_run(text[pos : m.start()])
        tok = m.group(0)
        run = paragraph.add_run(tok[2:-2] if tok.startswith("**") else tok[1:-1])
        if tok.startswith("**"):
            run.bold = True
        else:
            run.italic = True
        pos = m.end()
    if pos < len(text):
        paragraph.add_run(text[pos:])


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _set_up_page(doc, header: str) -> None:
    """A4, with the page number at the foot and the draft notice, if any, at the head."""
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin, section.right_margin, section.top_margin, section.bottom_margin = Cm(3.5), Cm(2.5), Cm(2.5), Cm(2.5)
    foot = section.footer.paragraphs[0]
    foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    foot._p.append(field)
    if header:
        head = section.header.paragraphs[0]
        head.alignment = WD_ALIGN_PARAGRAPH.CENTER
        head.add_run(header).bold = True


def markdown_to_docx(title: str, markdown: str, header: str = "") -> bytes:
    doc = DocxDocument()
    _set_up_page(doc, header)
    for name in ("Normal", "Heading 1", "Heading 2", "Heading 3"):
        style = doc.styles[name]
        style.font.name = "Times New Roman"
        style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:asciiTheme"), "")
        style.font.color.rgb = RGBColor(0, 0, 0)
    doc.styles["Normal"].font.size = Pt(12)
    doc.styles["Normal"].paragraph_format.space_after = Pt(8)
    lines = markdown.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        h = re.match(r"^(#{1,3})\s+(.*)$", line)
        if h:
            p = doc.add_heading("", level=len(h.group(1)))
            _add_inline(p, h.group(2))
            if len(h.group(1)) == 1:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            i += 1
            continue
        if line.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*-{3,}", lines[i + 1]):
            head = _cells(line)
            rows = []
            i += 2
            while i < len(lines) and lines[i].startswith("|"):
                rows.append(_cells(lines[i]))
                i += 1
            table = doc.add_table(rows=1, cols=len(head))
            table.style = "Table Grid"
            for j, c in enumerate(head):
                cell = table.rows[0].cells[j]
                cell.text = ""
                run = cell.paragraphs[0].add_run(c)
                run.bold = True
            for r in rows:
                cells = table.add_row().cells
                for j, c in enumerate(r[: len(head)]):
                    cells[j].text = ""
                    _add_inline(cells[j].paragraphs[0], c)
            continue
        if line.startswith(">"):
            quote = []
            while i < len(lines) and lines[i].startswith(">"):
                quote.append(lines[i].lstrip("> ").rstrip())
                i += 1
            p = doc.add_paragraph()
            _add_inline(p, " ".join(quote))
            for run in p.runs:
                run.font.size = Pt(10)
                run.font.color.rgb = RGBColor(0x6B, 0x67, 0x60)
            continue
        m = re.match(r"^\s*[-*]\s+(.*)$", line)
        if m:
            _add_inline(doc.add_paragraph(style="List Bullet"), m.group(1))
            i += 1
            continue
        # The first line always belongs here, even one that looks like a table but is not.
        para = [line.strip()]
        i += 1
        while i < len(lines) and lines[i].strip() and not _NEW_BLOCK.match(lines[i]):
            para.append(lines[i].strip())
            i += 1
        text = " ".join(para)
        p = doc.add_paragraph()
        if m := re.match(r"^(\d+\.)\s+(.*)$", text):
            p.paragraph_format.left_indent, p.paragraph_format.first_line_indent = Cm(1), Cm(-1)
            p.paragraph_format.tab_stops.add_tab_stop(Cm(1))
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            text = f"{m.group(1)}\t{m.group(2)}"
        elif re.fullmatch(r"\*\*IN THE [^*]*\*\*|versus", text):
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _add_inline(p, text)
    doc.core_properties.title = title[:250]
    doc.core_properties.comments = "Generated by Vidhi. Draft for review by a qualified advocate."
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
