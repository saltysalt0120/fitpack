"""Image shrinking, metadata stripping and contact (overview) sheets."""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from . import limits

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp"}
UNSUPPORTED_IMAGE_SUFFIXES = {".heic": "HEIC photos are not supported yet; export them as JPEG",
                              ".heif": "HEIF photos are not supported yet; export them as JPEG",
                              ".psd": "Photoshop files are not supported",
                              ".svg": "SVG drawings are not supported yet",
                              ".dwg": "CAD drawings (.dwg) cannot be read; export them as PDF",
                              ".dxf": "CAD drawings (.dxf) cannot be read; export them as PDF"}

# Fonts that can draw Chinese, Japanese and Korean labels, by platform
_CJK_FONTS = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "C:/Windows/Fonts/msjh.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/YuGothR.ttc",
    "C:/Windows/Fonts/malgun.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "C:/Windows/Fonts/segoeui.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
]


def _label_font(size: int):
    for path in _CJK_FONTS:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def shrink(src: Path, dest: Path, keep_metadata: bool = False) -> tuple[int, int]:
    """Save a smaller copy as JPEG (or PNG if it has transparency). Metadata such as
    GPS location and camera details is dropped unless keep_metadata is True.
    Returns the new (width, height). Raises UnidentifiedImageError if unreadable."""
    with Image.open(src) as im:
        exif = im.info.get("exif") if keep_metadata else None
        im.seek(0)                                   # first frame of animations
        im = ImageOps.exif_transpose(im)             # keep the photo the right way up
        im.thumbnail((limits.IMAGE_MAX_EDGE, limits.IMAGE_MAX_EDGE))
        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        clean = Image.new(im.mode if has_alpha else "RGB", im.size)
        clean.paste(im.convert(clean.mode))
        dest.parent.mkdir(parents=True, exist_ok=True)
        if has_alpha:
            dest = dest.with_suffix(".png")
            clean.save(dest, "PNG")
        else:
            kwargs = {"quality": limits.IMAGE_JPEG_QUALITY}
            if exif:
                kwargs["exif"] = exif
            clean.save(dest, "JPEG", **kwargs)
        return clean.size, dest


def contact_sheets(images: list[tuple[int, str, Path]], out_dir: Path) -> list[Path]:
    """Lay images out in numbered grids so a person or an AI can see many at once.
    images: list of (number, label, path to the shrunken image)."""
    per_sheet = limits.SHEET_COLUMNS * limits.SHEET_ROWS
    cell = limits.SHEET_CELL
    label_h = 44
    font = _label_font(22)
    sheets = []
    out_dir.mkdir(parents=True, exist_ok=True)
    for start in range(0, len(images), per_sheet):
        batch = images[start:start + per_sheet]
        rows = (len(batch) + limits.SHEET_COLUMNS - 1) // limits.SHEET_COLUMNS
        sheet = Image.new("RGB", (limits.SHEET_COLUMNS * cell, rows * (cell + label_h)), "white")
        draw = ImageDraw.Draw(sheet)
        for i, (number, label, path) in enumerate(batch):
            x = (i % limits.SHEET_COLUMNS) * cell
            y = (i // limits.SHEET_COLUMNS) * (cell + label_h)
            try:
                with Image.open(path) as im:
                    im = im.convert("RGB")
                    im.thumbnail((cell - 16, cell - 16))
                    sheet.paste(im, (x + (cell - im.width) // 2, y + (cell - im.height) // 2))
            except (OSError, UnidentifiedImageError):
                draw.text((x + 16, y + cell // 2), "(could not draw)", fill="gray", font=font)
            text = f"#{number}  {label}"
            while draw.textlength(text, font=font) > cell - 20 and len(text) > 8:
                text = text[:-2]
            if text != f"#{number}  {label}":
                text = text.rstrip() + "…"
            draw.rectangle([x, y + cell, x + cell, y + cell + label_h], fill="#f2f2f2")
            draw.text((x + 10, y + cell + 9), text, fill="black", font=font)
        path = out_dir / f"overview-{len(sheets) + 1:02d}.jpg"
        sheet.save(path, "JPEG", quality=85)
        sheets.append(path)
    return sheets
