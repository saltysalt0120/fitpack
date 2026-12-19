"""Turn one file or folder into an AI-readable output folder with an inventory."""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PIL import UnidentifiedImageError

from . import archives, bundle, documents, images, inventory, limits, office, sections as paper_sections

VIDEO_AUDIO_SUFFIXES = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".wmv",
                        ".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg"}


@dataclass
class Entry:
    number: int
    name: str                 # path as it appears to the user, e.g. "drawings.zip/A-01.jpg"
    kind: str                 # image, pdf, text, archive, office, media, other
    size: int
    status: str = ""          # "ok", "partial", "unreadable", "unpacked"
    paper: bool = False       # looks like a research paper (has section headings)
    figure_pages: list = field(default_factory=list)   # text PDFs: pages with pictures or charts
    source_path: Path | None = None
    detail: str = ""
    outputs: list[Path] = field(default_factory=list)


@dataclass
class BatchResult:
    source_name: str
    folder: Path
    entries: list[Entry]
    junk: int
    sheets: list[Path]
    bundles: list[Path] = field(default_factory=list)

    @property
    def readable(self) -> list[Entry]:
        return [e for e in self.entries if e.status in ("ok", "partial")]

    @property
    def unreadable(self) -> list[Entry]:
        return [e for e in self.entries if e.status == "unreadable"]


_UNSAFE = re.compile(r"[^\w.\-]+", re.UNICODE)


_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_name(name: str, max_len: int = 60) -> str:
    stem = _UNSAFE.sub("_", name).strip("._ ") or "file"
    stem = stem[:max_len].rstrip("._ ") or "file"
    if stem.split(".")[0].upper() in _WIN_RESERVED:      # names Windows refuses
        stem = "_" + stem
    return stem


def _kind(name: str) -> str:
    lower = name.lower()
    suffix = Path(lower).suffix
    if archives.archive_suffix(lower):
        return "archive"
    if suffix in images.IMAGE_SUFFIXES or suffix in images.UNSUPPORTED_IMAGE_SUFFIXES:
        return "image"
    if suffix == ".pdf":
        return "pdf"
    if suffix in documents.TEXT_SUFFIXES:
        return "text"
    if suffix in documents.OFFICE_SUFFIXES:
        return "office"
    if suffix in VIDEO_AUDIO_SUFFIXES:
        return "media"
    return "other"


def _walk(folder: Path) -> list[tuple[str, Path]]:
    found = []
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if any(p in limits.JUNK_DIRS for p in rel.parts):
            continue
        if path.is_file() and not path.is_symlink():
            found.append((rel.as_posix(), path))
    return found


def _new_batch_folder(out_root: Path, source_name: str, now: datetime, variant: str = "") -> Path:
    stem = Path(source_name).name
    for suffix in sorted(archives.ARCHIVE_SUFFIXES, key=len, reverse=True):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    else:
        stem = Path(source_name).stem if Path(source_name).suffix else stem
    base = out_root / f"{safe_name(stem, 60)}{'_' + variant if variant else ''}_FitPack"
    folder, n = base, 2
    while folder.exists():
        folder = base.with_name(f"{base.name}-{n}")
        n += 1
    folder.mkdir(parents=True)
    return folder


def process(source: Path, out_root: Path, keep_metadata: bool = False,
            now: datetime | None = None, on_progress=None, name: str | None = None,
            sections: set[str] | None = None, variant: str = "", keep_originals: bool = False) -> BatchResult:
    source = Path(source)
    now = now or datetime.now()
    display_name = name or source.name
    folder = _new_batch_folder(Path(out_root), display_name, now, variant)
    report = on_progress or (lambda stage, done, current: None)
    entries: list[Entry] = []
    junk = 0
    budget = {"files_left": limits.MAX_FILES_PER_BATCH, "bytes_left": limits.MAX_TOTAL_EXTRACTED_BYTES}

    with tempfile.TemporaryDirectory(prefix="fitpack-") as tmp:
        tmp = Path(tmp)
        if source.is_dir():
            queue = [(name, path, 0) for name, path in _walk(source)]
        else:
            queue = [(display_name, source, 0)]

        scratch_n = 0
        while queue:
            name, path, depth = queue.pop(0)
            if Path(name).name in limits.JUNK_NAMES or Path(name).name.startswith("._"):
                junk += 1
                continue
            report("reading", len(entries), Path(name).name)
            entry = Entry(number=len(entries) + 1, name=name, kind=_kind(name), size=path.stat().st_size)
            entries.append(entry)

            if entry.kind == "archive":
                if depth >= limits.MAX_ARCHIVE_DEPTH:
                    entry.status, entry.detail = "unreadable", "archive nested too deeply; unpack it by hand"
                    continue
                scratch_n += 1
                try:
                    result = archives.extract(path, tmp / f"a{scratch_n}", budget)
                except archives.ArchiveError as exc:
                    entry.status, entry.detail = "unreadable", str(exc)
                    continue
                budget["files_left"] -= len(result.files)
                budget["bytes_left"] -= result.bytes_written
                junk += result.junk
                entry.status = "unpacked"
                entry.detail = f"unpacked {len(result.files)} file(s)"
                children = [(f"{name}/{inner}", p, depth + 1) for inner, p in sorted(result.files)]
                queue[0:0] = children
                for inner, reason in result.skipped:
                    entries.append(Entry(number=len(entries) + 1, name=f"{name}/{inner}",
                                         kind=_kind(inner), size=0, status="unreadable", detail=reason))
                continue

            _convert(entry, path, folder, keep_metadata)
            if entry.status == "ok" and (entry.kind == "pdf" or entry.name.lower().endswith(".docx")):
                texts = [o for o in entry.outputs if o.suffix == ".txt"]
                entry.paper = bool(texts) and paper_sections.looks_like_paper(
                    "\n".join(t.read_text(encoding="utf-8") for t in texts))
                if sections:
                    _keep_sections(entry, set(sections))
            if keep_originals:
                _keep_original(entry, path, folder)

        _add_figures_fairly(entries, folder)

        sheets = images.contact_sheets(
            [(e.number, Path(e.name).name if len(imgs) == 1 else f"{Path(e.name).name} p{i + 1}", p)
             for e in entries if e.kind in ("image", "pdf-scan") and e.status == "ok"
             for imgs in [[o for o in e.outputs if o.suffix == ".jpg" or o.suffix == ".png"]]
             for i, p in enumerate(imgs)],
            folder / "details" / "overview",
        )

    report("packing", len(entries), "")
    batch = BatchResult(source_name=display_name, folder=folder, entries=entries, junk=junk, sheets=sheets)
    batch.bundles = bundle.build(batch, folder, lambda i, n: report("packing", i, f"page {i} of {n}"))
    inventory.write(batch, now)
    return batch


def _convert(entry: Entry, path: Path, folder: Path, keep_metadata: bool) -> None:
    base = f"{entry.number:04d}_{safe_name(Path(entry.name).stem)}"
    suffix = Path(entry.name).suffix.lower()
    try:
        if entry.kind == "image":
            if suffix in images.UNSUPPORTED_IMAGE_SUFFIXES:
                entry.status, entry.detail = "unreadable", images.UNSUPPORTED_IMAGE_SUFFIXES[suffix]
                return
            (w, h), out = images.shrink(path, folder / "details" / "images" / f"{base}.jpg", keep_metadata)
            entry.status, entry.detail, entry.outputs = "ok", f"image {w}×{h}", [out]
        elif entry.kind == "pdf":
            result = documents.pdf_to_text(path, folder / "details" / "text" / base)
            entry.outputs = result.parts
            if result.scanned:
                pages = documents.render_pages(path, folder / "details" / "images", base,
                                               limits.PDF_RENDER_MAX_PAGES, limits.PDF_RENDER_MAX_EDGE)
                if pages:
                    entry.outputs = pages + result.parts
                    shown = len(pages)
                    more = f" (first {shown} shown)" if shown < result.pages else ""
                    entry.status = "ok"
                    entry.detail = (f"{result.pages} page(s), scanned: no text layer, so each page is "
                                    f"saved as an image{more}; read the text off the image")
                    entry.kind = "pdf-scan"
                else:
                    entry.status, entry.detail = ("partial" if result.parts else "unreadable"), \
                        f"{result.pages} page(s); {result.note}"
            else:
                entry.status, entry.detail = "ok", f"{result.pages} page(s) of text"
                entry.figure_pages = result.figure_pages or []
                entry.source_path = path
        elif entry.kind == "text":
            entry.outputs = documents.text_copy(path, folder / "details" / "text" / base)
            entry.status, entry.detail = "ok", "text"
        elif entry.kind == "office":
            try:
                text, note = office.to_text(path, entry.name)
            except office.OfficeError as exc:
                entry.status, entry.detail = "unreadable", str(exc)
                return
            stem = folder / "details" / "text" / base
            stem.parent.mkdir(parents=True, exist_ok=True)
            src = stem.parent / f"{base}.office.txt"
            src.write_text(text, encoding="utf-8")
            entry.outputs = documents.text_copy(src, stem)
            src.unlink()
            entry.status, entry.detail = ("ok" if text.strip() else "partial"), note + ("" if text.strip() else "; no text found")
        elif entry.kind == "media":
            entry.status, entry.detail = "unreadable", \
                "video and audio are planned for a later version; the original is kept"
        else:
            entry.status, entry.detail = "unreadable", "file type not recognised; the original is kept"
    except documents.UnreadableError as exc:
        entry.status, entry.detail = "unreadable", str(exc)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        entry.status, entry.detail = "unreadable", f"could not open this file ({type(exc).__name__})"


def _keep_sections(entry: Entry, keep: set[str]) -> None:
    texts = [o for o in entry.outputs if o.suffix == ".txt"]
    if not texts:
        return
    full = "\n".join(t.read_text(encoding="utf-8") for t in texts)
    filtered, note = paper_sections.filter_text(full, keep)
    for t in texts[1:]:
        t.unlink()
    texts[0].write_text(filtered, encoding="utf-8")
    entry.outputs = [texts[0]] + [o for o in entry.outputs if o.suffix != ".txt"]
    entry.detail = f"{entry.detail}; {note}"


_PAGE_MARK = re.compile(r"^--- page (\d+) of \d+ ---$", re.M)


def _figure_candidates(entry: Entry) -> list[int]:
    texts = [o for o in entry.outputs if o.suffix == ".txt"]
    kept = {int(m) for t in texts for m in _PAGE_MARK.findall(t.read_text(encoding="utf-8"))}
    return [p for p in entry.figure_pages if p in kept][: limits.FIGURE_PAGES_MAX]


def _add_figures_fairly(entries: list, folder: Path) -> None:
    """Text PDFs: pages with charts or pictures are added as images, so figures are not lost.
    Only pages whose text was kept (after choosing sections) count. The whole batch shares one
    budget so the figures fit in a single PDF; it is spread evenly, one page per file per round."""
    image_pages = sum(len([o for o in e.outputs if o.suffix in (".jpg", ".png")])
                      for e in entries if e.kind in ("image", "pdf-scan") and e.status == "ok")
    budget = max(0, limits.FIGURE_PAGES_BATCH - image_pages)
    wanted = {e.number: _figure_candidates(e) for e in entries if e.status == "ok" and e.figure_pages}
    chosen = {n: [] for n in wanted}
    rnd = 0
    while budget > 0 and any(len(v) > rnd for v in wanted.values()):
        for n, pages in wanted.items():
            if budget > 0 and len(pages) > rnd:
                chosen[n].append(pages[rnd]); budget -= 1
        rnd += 1
    for e in entries:
        if e.number not in wanted:
            continue
        pages, left = sorted(chosen[e.number]), len(wanted[e.number]) - len(chosen[e.number])
        if pages:
            base = f"{e.number:04d}_{safe_name(Path(e.name).stem)}"
            imgs = documents.render_page_list(e.source_path, folder / "details" / "images", base, pages,
                                              limits.FIGURE_RENDER_MAX_EDGE)
            if imgs:
                e.outputs += imgs
                e.detail += f"; {len(imgs)} page(s) with figures or tables added as images (pages {', '.join(map(str, pages))})"
        if left:
            e.detail += f"; {left} more figure page(s) left out to keep everything in one PDF (pick fewer files or sections to include them)"


def _keep_original(entry: Entry, path: Path, folder: Path) -> None:
    parts = [safe_name(p, 80) for p in Path(entry.name).parts]
    target = folder / "details" / "originals" / Path(*parts)
    if len(str(target)) > 240:          # Windows path limit: keep it flat and short
        target = folder / "details" / "originals" / f"{entry.number:04d}_{safe_name(Path(entry.name).name, 60)}"
    if target.exists():
        target = target.with_name(f"{entry.number:04d}_{target.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, target)
