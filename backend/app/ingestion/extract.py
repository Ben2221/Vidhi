"""File validation and text extraction with page-level provenance."""

from __future__ import annotations

import io
import re
import shutil
import zipfile
from dataclasses import dataclass

PARSER_VERSION = "vidhi-extract/0.1"

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ALLOWED = {".pdf": PDF, ".docx": DOCX}

# A page with fewer meaningful characters than this is treated as scanned / low confidence.
MIN_TEXT_CHARS = 25
# DOCX has no fixed pages; group paragraphs into synthetic pages of roughly this many characters.
DOCX_PAGE_CHARS = 3000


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
                names = set(zf.namelist())
                if "word/document.xml" not in names:
                    raise FileRejected("File content is not a DOCX document")
                if any(n.lower().endswith("vbaproject.bin") for n in names):
                    raise FileRejected("Macro-enabled documents are not accepted")
        except zipfile.BadZipFile:
            raise FileRejected("File content is not a DOCX document")
    return ext, ALLOWED[ext]


def normalize(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _meaningful_chars(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9\u0900-\u097F]", text))


def ocr_available() -> bool:
    try:
        import pypdfium2  # noqa: F401
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return shutil.which("tesseract") is not None


def _ocr_pdf_page(data: bytes, index: int) -> tuple[str, float]:
    import pypdfium2 as pdfium
    import pytesseract

    pdf = pdfium.PdfDocument(data)
    try:
        image = pdf[index].render(scale=300 / 72).to_pil()
    finally:
        pdf.close()
    result = pytesseract.image_to_data(image, lang="eng", output_type=pytesseract.Output.DICT)
    words = [w for w in result["text"] if w.strip()]
    confs = [float(c) for c, w in zip(result["conf"], result["text"]) if w.strip() and float(c) >= 0]
    conf = (sum(confs) / len(confs) / 100.0) if confs else 0.0
    return " ".join(words), conf


def extract_pdf(data: bytes) -> list[ExtractedPage]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:  # noqa: BLE001
            raise FileRejected("Encrypted PDFs are not supported") from exc
    can_ocr = None
    pages: list[ExtractedPage] = []
    for i, page in enumerate(reader.pages):
        try:
            text = normalize(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - a single bad page must not lose the whole document
            text = ""
        if _meaningful_chars(text) >= MIN_TEXT_CHARS:
            pages.append(ExtractedPage(i + 1, text, "text", 1.0, False))
            continue
        if can_ocr is None:
            can_ocr = ocr_available()
        if can_ocr:
            try:
                ocr_text, conf = _ocr_pdf_page(data, i)
                ocr_text = normalize(ocr_text)
                pages.append(ExtractedPage(i + 1, ocr_text, "ocr", conf, conf < 0.75 or not ocr_text))
                continue
            except Exception:  # noqa: BLE001
                pass
        # Keep the page (no silent page loss) but flag it.
        pages.append(ExtractedPage(i + 1, text, "none" if not text else "text", 0.0, True))
    return pages


def extract_docx(data: bytes) -> list[ExtractedPage]:
    import docx

    d = docx.Document(io.BytesIO(data))
    blocks: list[str] = [p.text for p in d.paragraphs if p.text.strip()]
    for table in d.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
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


def extract(ext: str, data: bytes) -> list[ExtractedPage]:
    return extract_pdf(data) if ext == ".pdf" else extract_docx(data)
