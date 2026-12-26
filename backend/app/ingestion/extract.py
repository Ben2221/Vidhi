"""File validation and text extraction with page-level provenance."""

from __future__ import annotations

import io
import logging
import re
import shutil
import zipfile
from dataclasses import dataclass

from ..scripts_text import meaningful_chars

log = logging.getLogger("vidhi.extract")

PARSER_VERSION = "vidhi-extract/0.3"

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ALLOWED = {".pdf": PDF, ".docx": DOCX}

# A page with fewer meaningful characters than this is treated as scanned / low confidence.
MIN_TEXT_CHARS = 25
# DOCX has no fixed pages; group paragraphs into synthetic pages of roughly this many characters.
DOCX_PAGE_CHARS = 3000
# A DOCX is a zip archive: a small file can expand to many gigabytes. zipfile never reads past the
# declared size of an entry, so checking the declared sizes is enough.
MAX_DOCX_ENTRIES = 5000
MAX_DOCX_BYTES = 300 * 1024 * 1024
MAX_DOCX_XML_BYTES = 64 * 1024 * 1024
OCR_PAGE_TIMEOUT_SECONDS = 120


class FileRejected(ValueError):
    pass


@dataclass
class ExtractedPage:
    page_number: int
    text: str
    method: str  # text | ocr | none
    confidence: float
    low_confidence: bool


def validate_file(filename: str, data: bytes, max_bytes: int) -> tuple[str, str]:
    """Return (extension, content_type) or raise FileRejected. Checks magic bytes, not just names."""
    if not data:
        raise FileRejected("File is empty")
    if len(data) > max_bytes:
        raise FileRejected(f"File exceeds {max_bytes // (1024 * 1024)} MB limit")
    ext = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    if ext not in ALLOWED:
        raise FileRejected("Only PDF and DOCX files are supported")
    if ext == ".pdf":
        if not data[:1024].lstrip().startswith(b"%PDF-"):
            raise FileRejected("File content is not a PDF")
    else:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                entries = zf.infolist()
                names = {e.filename for e in entries}
                if "word/document.xml" not in names:
                    raise FileRejected("File content is not a DOCX document")
                if any(n.lower().endswith("vbaproject.bin") for n in names):
                    raise FileRejected("Macro-enabled documents are not accepted")
                if (len(entries) > MAX_DOCX_ENTRIES or sum(e.file_size for e in entries) > MAX_DOCX_BYTES
                        or any(e.file_size > MAX_DOCX_XML_BYTES for e in entries
                               if e.filename.lower().endswith((".xml", ".rels")))):
                    raise FileRejected("The document is too large when unpacked")
        except zipfile.BadZipFile:
            raise FileRejected("File content is not a DOCX document")
    return ext, ALLOWED[ext]


def normalize(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def ocr_available() -> bool:
    try:
        import pypdfium2  # noqa: F401
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return shutil.which("tesseract") is not None


def usable_languages(wanted: str) -> str:
    """The requested Tesseract languages that are installed, or English."""
    import pytesseract

    installed = set(pytesseract.get_languages(config=""))
    return "+".join(x for x in wanted.split("+") if x in installed) or "eng"


def _ocr_pdf_page(data: bytes, index: int, languages: str) -> tuple[str, float]:
    import pypdfium2 as pdfium
    import pytesseract

    pdf = pdfium.PdfDocument(data)
    try:
        image = pdf[index].render(scale=300 / 72).to_pil()
    finally:
        pdf.close()
    result = pytesseract.image_to_data(image, lang=languages, output_type=pytesseract.Output.DICT,
                                       timeout=OCR_PAGE_TIMEOUT_SECONDS)
    words = [w for w in result["text"] if w.strip()]
    confs = [float(c) for c, w in zip(result["conf"], result["text"]) if w.strip() and float(c) >= 0]
    conf = (sum(confs) / len(confs) / 100.0) if confs else 0.0
    return " ".join(words), conf


def extract_pdf(data: bytes, max_pages: int = 3000, ocr_languages: str = "eng") -> list[ExtractedPage]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        # Many court PDFs are encrypted with an empty password only to restrict printing or editing.
        try:
            opened = bool(reader.decrypt(""))
        except Exception as exc:  # noqa: BLE001
            raise FileRejected("This PDF uses a kind of encryption that is not supported") from exc
        if not opened:
            raise FileRejected("This PDF is password-protected. Remove the password and upload it again.")
    if len(reader.pages) > max_pages:
        raise FileRejected(f"The PDF has {len(reader.pages)} pages; the limit is {max_pages}. Split it into smaller files.")
    can_ocr = None
    pages: list[ExtractedPage] = []
    for i, page in enumerate(reader.pages):
        try:
            text = normalize(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - a single bad page must not lose the whole document
            text = ""
        if meaningful_chars(text) >= MIN_TEXT_CHARS:
            pages.append(ExtractedPage(i + 1, text, "text", 1.0, False))
            continue
        if can_ocr is None:
            can_ocr = ocr_available()
            if can_ocr:
                ocr_languages = usable_languages(ocr_languages)
        if can_ocr:
            try:
                ocr_text, conf = _ocr_pdf_page(data, i, ocr_languages)
                ocr_text = normalize(ocr_text)
                pages.append(ExtractedPage(i + 1, ocr_text, "ocr", conf, conf < 0.75 or not ocr_text))
                continue
            except Exception as exc:  # noqa: BLE001 - the page is kept and flagged below
                log.warning("OCR failed on page %d: %s", i + 1, type(exc).__name__)
        # Keep the page (no silent page loss) but flag it.
        pages.append(ExtractedPage(i + 1, text, "none" if not text else "text", 0.0, True))
    return pages


def extract_docx(data: bytes) -> list[ExtractedPage]:
    import docx
    from docx.table import Table

    d = docx.Document(io.BytesIO(data))
    blocks: list[str] = []
    for item in d.iter_inner_content():  # paragraphs and tables in the order they appear
        if not isinstance(item, Table):
            if item.text.strip():
                blocks.append(item.text)
            continue
        for row in item.rows:
            cells: list[str] = []
            previous = None
            for c in row.cells:
                if c._tc is not previous and c.text.strip():  # a merged cell is returned once per column
                    cells.append(c.text.strip())
                previous = c._tc
            if cells:
                blocks.append(" | ".join(cells))
    pages: list[ExtractedPage] = []
    buf: list[str] = []
    size = 0
    for b in blocks:
        if size + len(b) > DOCX_PAGE_CHARS and buf:
            pages.append(ExtractedPage(len(pages) + 1, normalize("\n\n".join(buf)), "text", 1.0, False))
            buf, size = [], 0
        buf.append(b)
        size += len(b)
    if buf or not pages:
        text = normalize("\n\n".join(buf))
        pages.append(ExtractedPage(len(pages) + 1, text, "text", 1.0 if text else 0.0, not text))
    return pages


def extract(ext: str, data: bytes, *, max_pages: int = 3000, ocr_languages: str = "eng") -> list[ExtractedPage]:
    return extract_pdf(data, max_pages, ocr_languages) if ext == ".pdf" else extract_docx(data)
