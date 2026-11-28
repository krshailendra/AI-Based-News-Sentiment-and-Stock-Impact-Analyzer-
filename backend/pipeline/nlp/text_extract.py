"""Attachment text extraction (spec 6.3). PDFs are downloaded once to data/raw/
and parsed with PyMuPDF. Scanned PDFs without a text layer are recorded as
`no_text_layer` and skipped (OCR is out of scope, spec 5)."""
from __future__ import annotations

import hashlib
import io
import logging
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from app.enums import TextStatus
from pipeline.ingest.http import PoliteClient, RequestFailedError, raw_path

log = logging.getLogger("nlp.text_extract")

# Average characters per page below which a PDF is treated as scanned (no text layer).
MIN_CHARS_PER_PAGE = 60
MAX_PAGES = 40           # board outcomes with full results run long; the text we need is up front
_WS = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES = re.compile(r"\n{3,}")


@dataclass
class Extracted:
    status: TextStatus
    text: str | None
    pages: int | None
    error: str | None = None

    @property
    def chars(self) -> int:
        return len(self.text or "")


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clean(text: str) -> str:
    text = _WS.sub(" ", text)
    text = "\n".join(line.strip() for line in text.splitlines())
    return _BLANK_LINES.sub("\n\n", text).strip()


def extract_pdf_bytes(data: bytes) -> Extracted:
    if not data.startswith(b"%PDF"):
        return Extracted(TextStatus.not_pdf, None, None, "body is not a PDF")
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            pages = doc.page_count
            parts = [doc[i].get_text() for i in range(min(pages, MAX_PAGES))]
    except (RuntimeError, ValueError) as exc:          # PyMuPDF raises these on corrupt files
        return Extracted(TextStatus.failed, None, None, f"{type(exc).__name__}: {exc}")
    text = clean("\n".join(parts))
    read_pages = max(1, min(pages, MAX_PAGES))
    if len(text) < MIN_CHARS_PER_PAGE * read_pages and len(text) < 400:
        return Extracted(TextStatus.no_text_layer, None, pages)
    return Extracted(TextStatus.ok, text, pages)


MAX_ZIP_MEMBER_BYTES = 30_000_000


def extract_zip_bytes(data: bytes) -> Extracted:
    """Some NSE attachments are ZIP archives of PDFs: extract each PDF inside
    (largest first) and join their text."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            members = sorted((m for m in zf.infolist() if m.filename.lower().endswith(".pdf")
                              and m.file_size <= MAX_ZIP_MEMBER_BYTES), key=lambda m: -m.file_size)
            if not members:
                return Extracted(TextStatus.not_pdf, None, None, "zip has no PDF")
            texts, pages, scanned = [], 0, 0
            for m in members[:5]:
                ext = extract_pdf_bytes(zf.read(m))
                pages += ext.pages or 0
                if ext.status == TextStatus.ok:
                    texts.append(ext.text)
                elif ext.status == TextStatus.no_text_layer:
                    scanned += 1
    except (zipfile.BadZipFile, OSError) as exc:
        return Extracted(TextStatus.failed, None, None, f"bad zip: {exc}")
    if texts:
        return Extracted(TextStatus.ok, "\n\n".join(texts), pages)
    return Extracted(TextStatus.no_text_layer if scanned else TextStatus.failed, None, pages)


def extract_attachment(data: bytes) -> Extracted:
    if data[:2] == b"PK":
        return extract_zip_bytes(data)
    return extract_pdf_bytes(data)


def pdf_cache_path(source_id: str, published, url: str = "") -> Path:  # noqa: ANN001 - datetime
    ext = ".zip" if url.lower().split("?")[0].endswith(".zip") else ".pdf"
    return raw_path("nse_pdfs", f"{source_id}{ext}", when=published)


def fetch_and_extract(client: PoliteClient, url: str, cache: Path) -> Extracted:
    try:
        path, _ = client.fetch_to_cache(url, cache, referer="https://www.nseindia.com/", accept="application/pdf,*/*",
                                        min_bytes=100, allow_status=(404,),
                                        validate=lambda b: b[:4] == b"%PDF" or b[:2] == b"PK")
    except RequestFailedError as exc:
        return Extracted(TextStatus.failed, None, None, str(exc))
    if path is None:
        return Extracted(TextStatus.not_pdf, None, None, "attachment missing (404) or not a PDF/ZIP")
    return extract_attachment(path.read_bytes())
