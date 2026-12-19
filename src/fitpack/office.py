"""Word, Excel and PowerPoint to plain text, fully offline."""

from __future__ import annotations

from pathlib import Path

OFFICE_NEW = {".docx", ".xlsx", ".xlsm", ".pptx"}
OFFICE_OLD = {".doc": "old Word format (.doc); open it and save as .docx",
              ".xls": "old Excel format (.xls); open it and save as .xlsx",
              ".ppt": "old PowerPoint format (.ppt); open it and save as .pptx",
              ".odt": "OpenDocument text is not supported yet; save as .docx",
              ".ods": "OpenDocument spreadsheet is not supported yet; save as .xlsx",
              ".odp": "OpenDocument presentation is not supported yet; save as .pptx"}

MAX_ROWS_PER_SHEET = 500
MAX_COLS = 30


class OfficeError(Exception):
    """The file could not be read. The message is shown in the inventory."""


def _cell(value) -> str:
    if value is None:
        return ""
    text = str(value).replace("\n", " ").replace("|", "/").strip()
    return text[:200]


def _table_md(rows: list[list[str]]) -> str:
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def docx_text(path: Path) -> tuple[str, str]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    d = docx.Document(str(path))
    out, tables = [], 0
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            text = p.text.strip()
            if not text:
                continue
            style = (p.style.name or "").lower() if p.style is not None else ""
            if style.startswith("heading"):
                level = "".join(ch for ch in style if ch.isdigit()) or "1"
                out.append("#" * min(int(level) + 1, 6) + " " + text)
            elif "list" in style:
                out.append("- " + text)
            else:
                out.append(text)
        elif tag == "tbl":
            tables += 1
            t = Table(child, d)
            out.append(_table_md([[_cell(c.text) for c in row.cells] for row in t.rows]))
    images = sum(1 for r in d.part.rels.values() if "image" in r.reltype)
    note = f"Word document, {len(out)} block(s), {tables} table(s)"
    if images:
        note += f"; {images} embedded picture(s) not shown yet"
    return "\n\n".join(x for x in out if x), note


def xlsx_text(path: Path) -> tuple[str, str]:
    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    parts, cut = [], False
    for ws in wb.worksheets:
        rows = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= MAX_ROWS_PER_SHEET:
                cut = True
                break
            rows.append([_cell(v) for v in row[:MAX_COLS]])
        table = _table_md(rows)
        parts.append(f"## Sheet: {ws.title}\n\n" + (table or "(empty)"))
    wb.close()
    note = f"Excel workbook, {len(wb.worksheets)} sheet(s)"
    if cut:
        note += f"; only the first {MAX_ROWS_PER_SHEET} rows of long sheets"
    note += "; formulas shown as their last saved values"
    return "\n\n".join(parts), note


def pptx_text(path: Path) -> tuple[str, str]:
    from pptx import Presentation

    prs = Presentation(str(path))
    parts, pictures = [], 0
    for n, slide in enumerate(prs.slides, 1):
        lines = [f"## Slide {n}"]
        for shape in slide.shapes:
            if shape.shape_type == 13:          # picture
                pictures += 1
            if getattr(shape, "has_table", False) and shape.has_table:
                lines.append(_table_md([[_cell(c.text) for c in r.cells] for r in shape.table.rows]))
            elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                text = shape.text_frame.text.strip()
                if text:
                    lines.append(text)
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append("Speaker notes: " + notes)
        parts.append("\n\n".join(lines))
    note = f"PowerPoint, {len(prs.slides)} slide(s)"
    if pictures:
        note += f"; {pictures} picture(s) not shown yet"
    return "\n\n".join(parts), note


def to_text(path: Path, name: str) -> tuple[str, str]:
    suffix = Path(name).suffix.lower()
    if suffix in OFFICE_OLD:
        raise OfficeError(OFFICE_OLD[suffix])
    try:
        if suffix == ".docx":
            return docx_text(path)
        if suffix in (".xlsx", ".xlsm"):
            return xlsx_text(path)
        if suffix == ".pptx":
            return pptx_text(path)
    except ImportError:
        raise OfficeError("Office support is not installed; reinstall FitPack")
    except Exception as exc:  # damaged, password-protected, or not really Office
        msg = str(exc).lower()
        if _looks_encrypted(path) or "encrypt" in msg or "password" in msg:
            raise OfficeError("password-protected Office file; FitPack cannot open it without the password")
        raise OfficeError(f"could not open this Office file ({type(exc).__name__})")
    raise OfficeError("file type not recognised")


def _looks_encrypted(path: Path) -> bool:
    # Password-protected Office files are stored in the old OLE container, not zip.
    with open(path, "rb") as fh:
        return fh.read(8) == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
