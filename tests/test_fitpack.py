import io
import json
import socket
import tarfile
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfWriter

from fitpack import pipeline
from fitpack.cli import main


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """FitPack must never touch the network."""
    def refuse(*a, **k):
        raise AssertionError("FitPack tried to use the network")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def jpeg_bytes(color="red", size=(2400, 1800), gps=True):
    im = Image.new("RGB", size, color)
    buf = io.BytesIO()
    exif = Image.Exif()
    if gps:
        exif[0x010F] = "SecretCam"        # camera make
        exif[0x8825] = {1: "N", 2: (25.0, 2.0, 30.0)}  # GPS
    im.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def text_pdf(path, text="Hello pipe drawing for the bridge crossing section", pages=2):
    # tiny hand-written PDF with a real text layer
    objs = []
    kids = []
    content = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    n = 3
    page_ids = []
    for _ in range(pages):
        page_ids.append(n); n += 2
    font_id = n
    objs.append((1, b"<< /Type /Catalog /Pages 2 0 R >>"))
    objs.append((2, f"<< /Type /Pages /Kids [{' '.join(f'{i} 0 R' for i in page_ids)}] /Count {pages} >>".encode()))
    for pid in page_ids:
        objs.append((pid, f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {pid+1} 0 R "
                          f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode()))
        objs.append((pid + 1, b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"))
    objs.append((font_id, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"))
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for num, body in sorted(objs):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {font_id + 1}\n0000000000 65535 f \n".encode()
    for i in range(1, font_id + 1):
        out += f"{offsets[i]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {font_id + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    Path(path).write_bytes(bytes(out))


def blank_pdf(path, pages=3):
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(612, 792)
    with open(path, "wb") as f:
        w.write(f)


def run(src, out):
    return pipeline.process(src, out, now=datetime(2026, 12, 19, 14, 0, 0))


def by_name(batch, suffix):
    return next(e for e in batch.entries if e.name.endswith(suffix))


def test_zip_with_16_images_and_cjk_names(tmp_path):
    z = tmp_path / "drawings.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for i in range(16):
            zf.writestr(f"圖面/管線圖-{i:02d}.jpg", jpeg_bytes(color=(i * 15, 80, 120)))
        zf.writestr("__MACOSX/._x", b"junk")
        zf.writestr(".DS_Store", b"junk")
    batch = run(z, tmp_path / "out")
    imgs = [e for e in batch.entries if e.kind == "image"]
    assert len(imgs) == 16 and all(e.status == "ok" for e in imgs)
    assert "管線圖-00.jpg" in imgs[0].name
    assert batch.junk == 2
    assert len(batch.sheets) == 2                       # 9 + 7
    with Image.open(imgs[0].outputs[0]) as im:
        assert max(im.size) <= 1600
        assert not im.getexif()                         # metadata removed
    inv = (batch.folder / "INVENTORY.md").read_text(encoding="utf-8")
    assert "External content" in inv and "Ready to read: 16" in inv
    assert str(tmp_path) not in inv                     # no absolute paths leak


def test_big5_filenames_without_utf8_flag(tmp_path):
    z = tmp_path / "old-windows.zip"
    name = "工程圖.jpg"
    raw = name.encode("cp950")
    placeholder = "X" * (len(raw) - 4) + ".jpg"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(placeholder, jpeg_bytes())
    # like old Chinese Windows zippers: Big5 bytes, no UTF-8 flag
    z.write_bytes(z.read_bytes().replace(placeholder.encode(), raw))
    batch = run(z, tmp_path / "out")
    assert any(e.name.endswith("工程圖.jpg") and e.status == "ok" for e in batch.entries)


def test_nested_zip(tmp_path):
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as zf:
        zf.writestr("notes.txt", "內層的說明文字")
    outer = tmp_path / "outer.zip"
    with zipfile.ZipFile(outer, "w") as zf:
        zf.writestr("inner.zip", inner.getvalue())
    batch = run(outer, tmp_path / "out")
    note = by_name(batch, "notes.txt")
    assert note.name == "outer.zip/inner.zip/notes.txt" and note.status == "ok"
    assert "內層" in note.outputs[0].read_text(encoding="utf-8")


def test_zip_slip_refused(tmp_path):
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../../escape.txt", "x")
        zf.writestr("/etc/evil.txt", "x")
        zf.writestr("ok.txt", "fine")
    batch = run(z, tmp_path / "out")
    assert not (tmp_path / "escape.txt").exists()
    refused = [e for e in batch.entries if "unsafe path" in e.detail]
    assert len(refused) == 2
    assert by_name(batch, "ok.txt").status == "ok"


def test_encrypted_zip_entry_reported(tmp_path):
    z = tmp_path / "locked.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("secret.txt", "x")
    data = bytearray(z.read_bytes())
    # set the "encrypted" flag bit in both local and central headers
    for sig in (b"PK\x03\x04", b"PK\x01\x02"):
        i = data.find(sig)
        off = i + (6 if sig == b"PK\x03\x04" else 8)
        data[off] |= 0x1
    z.write_bytes(bytes(data))
    batch = run(z, tmp_path / "out")
    e = by_name(batch, "secret.txt")
    assert e.status == "unreadable" and "password" in e.detail


def test_damaged_zip(tmp_path):
    z = tmp_path / "broken.zip"
    z.write_bytes(b"PK\x03\x04not really a zip")
    batch = run(z, tmp_path / "out")
    assert batch.entries[0].status == "unreadable"
    assert "damaged" in batch.entries[0].detail


def test_pdfs_text_and_scanned(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    text_pdf(folder / "spec.pdf")
    blank_pdf(folder / "scan.pdf")
    batch = run(folder, tmp_path / "out")
    spec = by_name(batch, "spec.pdf")
    assert spec.status == "ok" and "Hello pipe drawing" in spec.outputs[0].read_text(encoding="utf-8")
    scan = by_name(batch, "scan.pdf")
    assert scan.status == "ok" and "scanned" in scan.detail
    assert len([o for o in scan.outputs if o.suffix == ".jpg"]) == 3
    assert len(batch.sheets) == 1                       # 3 rendered pages on one overview


def test_unsupported_types_listed_not_skipped(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / "clip.mov").write_bytes(b"\x00" * 100)
    (folder / "report.docx").write_bytes(b"PK")
    (folder / "photo.heic").write_bytes(b"x")
    (folder / "a.rar").write_bytes(b"Rar!")
    batch = run(folder, tmp_path / "out")
    assert len(batch.unreadable) == 4
    for e in batch.unreadable:
        assert e.detail
        assert not (batch.folder / "details" / "originals").exists()   # originals are not copied by default


def test_tar_and_big5_text(tmp_path):
    t = tmp_path / "pack.tar.gz"
    payload = "管線規格：DN600".encode("cp950")
    with tarfile.open(t, "w:gz") as tf:
        info = tarfile.TarInfo("spec.txt")
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))
    batch = run(t, tmp_path / "out")
    e = by_name(batch, "spec.txt")
    assert "DN600" in e.outputs[0].read_text(encoding="utf-8")
    assert "管線" in e.outputs[0].read_text(encoding="utf-8")


def test_json_inventory_and_cli(tmp_path, capsys):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.jpg").write_bytes(jpeg_bytes())
    assert main(["run", str(tmp_path / "in"), "--out", str(tmp_path / "out")]) == 0
    folder = next((tmp_path / "out").iterdir())
    data = json.loads((folder / "details" / "inventory.json").read_text(encoding="utf-8"))
    assert data["external_content"] is True and data["files"][0]["status"] == "ok"
    assert "ready to read: 1" in capsys.readouterr().out


def test_watch_once(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "b.jpg").write_bytes(jpeg_bytes())
    out = tmp_path / "out"
    assert main(["watch", str(inbox), "--out", str(out), "--once", "--settle", "0.1", "--no-open"]) == 0
    assert (out / "b_FitPack" / "INVENTORY.md").exists()
    # second pass does not redo the same item
    before = len(list(out.iterdir()))
    main(["watch", str(inbox), "--out", str(out), "--once", "--settle", "0.1", "--no-open"])
    assert len(list(out.iterdir())) == before


def test_output_folder_name(tmp_path):
    z = tmp_path / "竣工圖.tar.gz"
    with tarfile.open(z, "w:gz") as tf:
        info = tarfile.TarInfo("a.txt"); info.size = 1; tf.addfile(info, io.BytesIO(b"x"))
    first = run(z, tmp_path / "out")
    second = run(z, tmp_path / "out")
    assert first.folder.name == "竣工圖_FitPack" and second.folder.name == "竣工圖_FitPack-2"


def test_single_pdf_bundle(tmp_path):
    from pypdf import PdfReader
    z = tmp_path / "pack.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for i in range(12):
            zf.writestr(f"圖-{i}.jpg", jpeg_bytes(color=(i * 20, 50, 50)))
        zf.writestr("說明.txt", "這是說明文字")
    batch = run(z, tmp_path / "out")
    names = sorted(p.name for p in batch.bundles)
    assert names == ["pack_for_AI.md", "pack_for_AI.pdf"]
    pdf = next(p for p in batch.bundles if p.suffix == ".pdf")
    assert len(PdfReader(pdf).pages) == 1 + 2 + 12       # list, 2 overviews, 12 images
    md = next(p for p in batch.bundles if p.suffix == ".md").read_text(encoding="utf-8")
    assert "這是說明文字" in md and "External content" in md


def test_windows_safe_names():
    assert pipeline.safe_name("CON") == "_CON"
    assert pipeline.safe_name("nul.txt") == "_nul.txt"
    assert pipeline.safe_name("a:b*c?.pdf") == "a_b_c_.pdf"
    assert not pipeline.safe_name("trailing. ").endswith((".", " "))


def test_office_files(tmp_path):
    import docx, openpyxl
    from pptx import Presentation
    from pptx.util import Inches
    folder = tmp_path / "in"
    folder.mkdir()
    d = docx.Document()
    d.add_heading("管線更換報價", level=1)
    d.add_paragraph("請於週五前回覆。")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "品項", "數量"
    t.cell(1, 0).text, t.cell(1, 1).text = "DN600 鋼管", "12"
    d.save(folder / "quote.docx")
    wb = openpyxl.Workbook()
    wb.active.title = "Parts"
    wb.active.append(["Item", "Qty"])
    wb.active.append(["Clamp", 4])
    wb.create_sheet("Notes").append(["checked"])
    wb.save(folder / "parts.xlsx")
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Repair plan"
    s.placeholders[1].text = "Phase 1: inspect"
    s.notes_slide.notes_text_frame.text = "mention budget"
    prs.save(folder / "plan.pptx")
    (folder / "old.doc").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100)
    (folder / "locked.docx").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100)

    batch = run(folder, tmp_path / "out")
    q = by_name(batch, "quote.docx")
    text = q.outputs[0].read_text(encoding="utf-8")
    assert q.status == "ok" and "管線更換報價" in text and "DN600 鋼管" in text and "| 品項 | 數量 |" in text
    x = by_name(batch, "parts.xlsx")
    xt = x.outputs[0].read_text(encoding="utf-8")
    assert "Sheet: Parts" in xt and "Clamp" in xt and "Sheet: Notes" in xt
    p = by_name(batch, "plan.pptx")
    pt = p.outputs[0].read_text(encoding="utf-8")
    assert "Repair plan" in pt and "Speaker notes: mention budget" in pt
    assert "save as .docx" in by_name(batch, "old.doc").detail
    assert "password" in by_name(batch, "locked.docx").detail
    assert [p.suffix for p in batch.bundles] == [".md"]   # text only: one Markdown file, no PDF
    md = batch.bundles[0].read_text(encoding="utf-8")
    assert "DN600 鋼管" in md and "Speaker notes: mention budget" in md and "Could NOT be read" in md


def test_many_text_pdfs_fit_in_one_file(tmp_path):
    folder = tmp_path / "papers"
    folder.mkdir()
    for i in range(29):
        text_pdf(folder / f"paper_{i:02d}.pdf", text="Results show a significant effect in the treatment group", pages=20)
    batch = run(folder, tmp_path / "out")
    assert [p.suffix for p in batch.bundles] == [".md"]
    md = batch.bundles[0].read_text(encoding="utf-8")
    assert md.count("## #") == 29 and batch.bundles[0].stat().st_size < 2_000_000


PAPER = """Social capital and export performance
Jane Doe
Abstract
We study ties.
1. Introduction
Exports matter.
2. LITERATURE REVIEW
Ties help.
2.2 Hypothesis development
H1: Ties increase exports.
3. Method
We surveyed 300 firms.
4. Results
Significant.
5. Discussion
Extends theory.
References
Smith 2020.
"""


def test_keep_only_some_sections(tmp_path):
    import docx
    folder = tmp_path / "in"
    folder.mkdir()
    d = docx.Document()
    for line in PAPER.splitlines():
        d.add_paragraph(line)
    d.save(folder / "paper.docx")
    (folder / "memo.docx").write_bytes(b"")
    d2 = docx.Document(); d2.add_paragraph("Results are good. Please review."); d2.save(folder / "memo.docx")
    batch = pipeline.process(folder, tmp_path / "out", sections={"litreview", "hypotheses", "discussion"})
    md = next(p for p in batch.bundles if p.suffix == ".md").read_text(encoding="utf-8")
    assert "Ties help." in md and "H1: Ties increase exports." in md and "Extends theory." in md
    assert "We surveyed 300 firms." not in md and "Smith 2020." not in md
    assert "Social capital and export performance" in md          # title kept
    assert "removed: Abstract, Introduction, Method, Results, References" in by_name(batch, "paper.docx").detail
    memo = by_name(batch, "memo.docx")
    assert "kept the whole text" in memo.detail and "Results are good." in md


def test_figure_pages_of_text_pdf_are_added(tmp_path):
    from pypdf import PdfReader, PdfWriter
    folder = tmp_path / "in"
    folder.mkdir()
    text_pdf(tmp_path / "t.pdf", text="Results show a significant effect in the treatment group", pages=2)
    chart = Image.new("RGB", (900, 600), "white")
    from PIL import ImageDraw
    ImageDraw.Draw(chart).rectangle([100, 100, 800, 500], outline="black", width=6)
    chart.save(tmp_path / "c.pdf", "PDF")
    w = PdfWriter()
    for f in ("t.pdf", "c.pdf"):
        for page in PdfReader(tmp_path / f).pages:
            w.add_page(page)
    with open(folder / "paper.pdf", "wb") as fh:
        w.write(fh)
    batch = run(folder, tmp_path / "out")
    e = by_name(batch, "paper.pdf")
    assert "1 page(s) with figures" in e.detail
    names = sorted(p.suffix for p in batch.bundles)
    assert names == [".md", ".pdf"]
    md = next(p for p in batch.bundles if p.suffix == ".md").read_text(encoding="utf-8")
    assert "[p. 1]" in md and "--- page" not in md and "matching _for_AI.pdf" in md


def test_many_papers_share_one_figure_budget(tmp_path, monkeypatch):
    """A batch of papers with many figures still gives one PDF; figures are spread evenly."""
    from pypdf import PdfReader, PdfWriter
    from PIL import ImageDraw
    from fitpack import limits
    monkeypatch.setattr(limits, "FIGURE_PAGES_BATCH", 4)
    folder = tmp_path / "in"
    folder.mkdir()
    chart = Image.new("RGB", (900, 600), "white")
    ImageDraw.Draw(chart).rectangle([100, 100, 800, 500], outline="black", width=6)
    chart.save(tmp_path / "c.pdf", "PDF")
    text_pdf(tmp_path / "t.pdf", text="Results show a significant effect in the treatment group", pages=4)
    for n in range(3):
        w = PdfWriter()
        for f in ("t.pdf", "c.pdf", "c.pdf"):
            for page in PdfReader(tmp_path / f).pages:
                w.add_page(page)
        with open(folder / f"paper{n}.pdf", "wb") as fh:
            w.write(fh)
    batch = run(folder, tmp_path / "out")
    import re as _re
    added = [int(_re.search(r"(\d+) page\(s\) with figures", by_name(batch, f"paper{n}.pdf").detail).group(1))
             for n in range(3)]
    assert sum(added) == 4 and min(added) >= 1
    assert sorted(p.suffix for p in batch.bundles) == [".md", ".pdf"]
    assert any("left out" in by_name(batch, f"paper{n}.pdf").detail for n in range(3))
