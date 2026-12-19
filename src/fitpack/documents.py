"""PDF text extraction and plain-text files."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from PIL import ImageOps
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from . import limits

TEXT_SUFFIXES = {".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm",
                 ".log", ".yaml", ".yml", ".ini", ".rtf"}
OFFICE_SUFFIXES = {".docx", ".doc", ".xlsx", ".xlsm", ".xls", ".pptx", ".ppt", ".odt", ".ods", ".odp"}


@dataclass
class PdfResult:
    pages: int
    parts: list[Path]
    scanned: bool
    note: str = ""
    figure_pages: list[int] = None      # 1-based pages that hold pictures or charts


class UnreadableError(Exception):
    """This file cannot be read. The message is shown in the inventory."""


def pdf_to_text(src: Path, dest_stem: Path) -> PdfResult:
    try:
        reader = PdfReader(src)
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    raise UnreadableError("password-protected PDF; FitPack cannot open it without the password")
            except UnreadableError:
                raise
            except Exception:
                raise UnreadableError("password-protected PDF; FitPack cannot open it without the password")
        pages = reader.pages
        texts, figures = [], []
        for n, page in enumerate(pages, 1):
            try:
                texts.append(page.extract_text() or "")
            except Exception:
                texts.append("")
            if _has_figure(page, texts[-1]):
                figures.append(n)
    except UnreadableError:
        raise
    except (PdfReadError, OSError, ValueError) as exc:
        raise UnreadableError(f"damaged or invalid PDF ({type(exc).__name__})")

    count = len(texts)
    total_chars = sum(len(t.strip()) for t in texts)
    scanned = count > 0 and total_chars / count < limits.PDF_MIN_CHARS_PER_PAGE
    parts = []
    if total_chars:
        dest_stem.parent.mkdir(parents=True, exist_ok=True)
        size = limits.PDF_PAGES_PER_PART
        for start in range(0, count, size):
            chunk = texts[start:start + size]
            suffix = "" if count <= size else f".part{start // size + 1:02d}"
            path = dest_stem.parent / f"{dest_stem.name}{suffix}.txt"
            body = "\n\n".join(
                f"--- page {start + i + 1} of {count} ---\n{t.strip()}" for i, t in enumerate(chunk)
            )
            path.write_text(body + "\n", encoding="utf-8")
            parts.append(path)
    note = ""
    if scanned:
        note = ("looks scanned (little or no text layer); text recognition (OCR) is planned for a "
                "later version, so read the original PDF for its content")
    return PdfResult(pages=count, parts=parts, scanned=scanned, note=note, figure_pages=figures)


_FIG_CAPTION = re.compile(r"(?im)^\s*(figure|fig\.|chart|圖)\s*[\d一二三四五六七八九十]+")


def _has_figure(page, text: str) -> bool:
    """A page with a real picture (not a tiny logo) or a figure caption."""
    try:
        res = page.get("/Resources") or {}
        xobj = res.get("/XObject") or {}
        for ref in xobj.values():
            obj = ref.get_object()
            if obj.get("/Subtype") == "/Image" and int(obj.get("/Width", 0)) * int(obj.get("/Height", 0)) > 120_000:
                return True
            if obj.get("/Subtype") == "/Form":
                inner = (obj.get("/Resources") or {}).get("/XObject") or {}
                for r2 in inner.values():
                    o2 = r2.get_object()
                    if o2.get("/Subtype") == "/Image" and int(o2.get("/Width", 0)) * int(o2.get("/Height", 0)) > 120_000:
                        return True
    except Exception:
        pass
    return bool(_FIG_CAPTION.search(text or ""))


def render_pages(src: Path, dest_dir: Path, stem: str, max_pages: int, max_edge: int) -> list[Path]:
    """Render PDF pages to JPEG so scanned drawings can still be seen. Returns image paths."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return []
    paths = []
    try:
        pdf = pdfium.PdfDocument(str(src))
    except Exception:
        return []
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        count = len(pdf)
        for i in range(min(count, max_pages)):
            page = pdf[i]
            w, h = page.get_size()
            scale = max_edge / max(w, h)
            image = page.render(scale=scale).to_pil().convert("RGB")
            image = ImageOps.autocontrast(image, cutoff=(2, 0.5))   # faded scans become legible
            suffix = "" if count == 1 else f".p{i + 1:03d}"
            path = dest_dir / f"{stem}{suffix}.jpg"
            image.save(path, "JPEG", quality=85)
            paths.append(path)
            page.close()
    finally:
        pdf.close()
    return paths


def render_page_list(src: Path, dest_dir: Path, stem: str, pages: list[int], max_edge: int) -> list[Path]:
    """Render chosen 1-based pages to JPEG (used for figure pages of text PDFs)."""
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(src))
    except Exception:
        return []
    out = []
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        for n in pages:
            if not 1 <= n <= len(pdf):
                continue
            page = pdf[n - 1]
            w, h = page.get_size()
            image = page.render(scale=max_edge / max(w, h)).to_pil().convert("RGB")
            path = dest_dir / f"{stem}.fig-p{n:03d}.jpg"
            image.save(path, "JPEG", quality=85)
            out.append(path)
            page.close()
    finally:
        pdf.close()
    return out


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp950", "big5hkscs", "gb18030", "shift_jis", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def text_copy(src: Path, dest_stem: Path) -> list[Path]:
    """Copy a text file as UTF-8, split into parts if it is very large."""
    text = _decode(src.read_bytes())
    dest_stem.parent.mkdir(parents=True, exist_ok=True)
    encoded = text.encode("utf-8")
    if len(encoded) <= limits.TEXT_MAX_BYTES_PER_PART:
        path = dest_stem.parent / f"{dest_stem.name}.txt"
        path.write_text(text, encoding="utf-8")
        return [path]
    parts, current, size = [], [], 0
    for line in text.splitlines(keepends=True):
        n = len(line.encode("utf-8"))
        if current and size + n > limits.TEXT_MAX_BYTES_PER_PART:
            parts.append("".join(current))
            current, size = [], 0
        current.append(line)
        size += n
    if current:
        parts.append("".join(current))
    paths = []
    for i, body in enumerate(parts, 1):
        path = dest_stem.parent / f"{dest_stem.name}.part{i:02d}.txt"
        path.write_text(body, encoding="utf-8")
        paths.append(path)
    return paths
