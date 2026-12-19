"""Safe extraction of zip / tar / 7z archives.

Never trusts paths inside an archive: absolute paths, '..' segments and links
are refused, and sizes are checked before anything is written, so a hostile
archive cannot write outside the scratch folder or fill the disk.
"""

from __future__ import annotations

import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import limits

ARCHIVE_SUFFIXES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".7z", ".rar")


def archive_suffix(name: str) -> str | None:
    lower = name.lower()
    for suffix in sorted(ARCHIVE_SUFFIXES, key=len, reverse=True):
        if lower.endswith(suffix):
            return suffix
    return None


class ArchiveError(Exception):
    """The archive as a whole could not be opened. The message is shown to the user."""


@dataclass
class Extraction:
    files: list[tuple[str, Path]] = field(default_factory=list)   # (name inside archive, extracted path)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (name inside archive, reason)
    junk: int = 0
    bytes_written: int = 0


def _safe_relative(name: str) -> PurePosixPath | None:
    """Return a safe relative path for an archive member, or None if it must be refused."""
    name = name.replace("\\", "/")
    path = PurePosixPath(name)
    if path.is_absolute() or name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        return None
    parts = [p for p in path.parts if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return PurePosixPath(*parts)


def _is_junk(rel: PurePosixPath) -> bool:
    return rel.name in limits.JUNK_NAMES or rel.name.startswith("._") or any(
        p in limits.JUNK_DIRS for p in rel.parts
    )


def decode_zip_name(info: zipfile.ZipInfo) -> str:
    """Zip files made on Chinese-language Windows store names in Big5/GBK without
    saying so; Python then shows them as garbage. Recover the real name."""
    if info.flag_bits & 0x800:          # the archive says the name is UTF-8
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for encoding in ("utf-8", "cp950", "big5hkscs", "gb18030", "shift_jis"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return info.filename


def _check_budget(state: Extraction, size: int, budget: dict) -> str | None:
    if len(state.files) >= budget["files_left"]:
        return "too many files in one batch"
    if state.bytes_written + size > budget["bytes_left"]:
        return "batch is too large to unpack safely"
    return None


def extract(archive: Path, dest: Path, budget: dict) -> Extraction:
    suffix = archive_suffix(archive.name)
    dest.mkdir(parents=True, exist_ok=True)
    if suffix == ".zip":
        return _extract_zip(archive, dest, budget)
    if suffix == ".7z":
        return _extract_7z(archive, dest, budget)
    if suffix == ".rar":
        raise ArchiveError("RAR is not supported; convert it to zip first")
    return _extract_tar(archive, dest, budget)


def _write_member(state: Extraction, dest: Path, rel: PurePosixPath, display: str, data_iter) -> None:
    target = dest.joinpath(*rel.parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with open(target, "wb") as fh:
        for chunk in data_iter:
            written += len(chunk)
            fh.write(chunk)
    state.bytes_written += written
    state.files.append((display, target))


def _extract_zip(archive: Path, dest: Path, budget: dict) -> Extraction:
    state = Extraction()
    try:
        zf = zipfile.ZipFile(archive)
    except zipfile.BadZipFile:
        raise ArchiveError("not a valid zip file, or the file is damaged")
    with zf:
        for info in zf.infolist():
            display = decode_zip_name(info)
            if info.is_dir():
                continue
            rel = _safe_relative(display)
            if rel is None:
                state.skipped.append((display, "unsafe path inside the archive; refused"))
                continue
            if _is_junk(rel):
                state.junk += 1
                continue
            if info.flag_bits & 0x1:
                state.skipped.append((display, "password-protected; FitPack cannot open it without the password"))
                continue
            if info.compress_size and info.file_size / info.compress_size > limits.MAX_COMPRESSION_RATIO:
                state.skipped.append((display, "suspicious compression ratio (possible zip bomb); refused"))
                continue
            problem = _check_budget(state, info.file_size, budget)
            if problem:
                state.skipped.append((display, problem))
                continue
            try:
                with zf.open(info) as src:
                    _write_member(state, dest, rel, str(rel), iter(lambda: src.read(1 << 20), b""))
            except (NotImplementedError, RuntimeError, zipfile.BadZipFile, OSError) as exc:
                state.skipped.append((display, f"could not unpack this entry ({type(exc).__name__})"))
    return state


def _extract_tar(archive: Path, dest: Path, budget: dict) -> Extraction:
    state = Extraction()
    try:
        tf = tarfile.open(archive)
    except (tarfile.TarError, OSError):
        raise ArchiveError("not a valid tar archive, or the file is damaged")
    with tf:
        for member in tf.getmembers():
            if member.isdir():
                continue
            rel = _safe_relative(member.name)
            if rel is None or not member.isfile():
                state.skipped.append((member.name, "unsafe path or link inside the archive; refused"))
                continue
            if _is_junk(rel):
                state.junk += 1
                continue
            problem = _check_budget(state, member.size, budget)
            if problem:
                state.skipped.append((member.name, problem))
                continue
            src = tf.extractfile(member)
            if src is None:
                state.skipped.append((member.name, "could not read this entry"))
                continue
            with src:
                _write_member(state, dest, rel, str(rel), iter(lambda: src.read(1 << 20), b""))
    return state


def _extract_7z(archive: Path, dest: Path, budget: dict) -> Extraction:
    try:
        import py7zr  # optional dependency
    except ImportError:
        raise ArchiveError("7z support is not installed; run: pip install 'fitpack[7z]'")
    state = Extraction()
    try:
        with py7zr.SevenZipFile(archive, "r") as zf:
            if zf.needs_password():
                raise ArchiveError("password-protected; FitPack cannot open it without the password")
            entries = [e for e in zf.list() if not e.is_directory]
            wanted = []
            for entry in entries:
                rel = _safe_relative(entry.filename)
                if rel is None:
                    state.skipped.append((entry.filename, "unsafe path inside the archive; refused"))
                elif _is_junk(rel):
                    state.junk += 1
                else:
                    problem = _check_budget(state, entry.uncompressed, budget)
                    if problem:
                        state.skipped.append((entry.filename, problem))
                    else:
                        wanted.append(entry.filename)
            scratch = dest / ".7z-scratch"
            zf.extract(path=scratch, targets=wanted)
        for name in wanted:
            rel = _safe_relative(name)
            src = scratch.joinpath(*rel.parts)
            if src.is_file():
                target = dest.joinpath(*rel.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                src.replace(target)
                state.bytes_written += target.stat().st_size
                state.files.append((str(rel), target))
    except ArchiveError:
        raise
    except Exception as exc:  # py7zr raises many types
        raise ArchiveError(f"could not open this 7z file ({type(exc).__name__})")
    return state
