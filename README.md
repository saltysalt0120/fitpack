# FitPack

**Turn any pile of files into one PDF that any AI can read.** Runs fully on your computer.

AI chats choke on real-world attachments: zips they won't open, more than 20 files, 200 MB of scans, photos with no text layer. Then they hand the work back to you: *"please unzip it and upload the files one by one."*

FitPack does that work first. Drop in a zip, a folder or a pile of files, and you get back **one or two files** to drag into ChatGPT, Claude or Gemini: a Markdown file with all the text, and a PDF with the images and scanned pages.

- a numbered list of everything inside, **including what could not be read and why**, so the AI doesn't guess
- overview sheets: 9 thumbnails per page, each labelled `#n filename`, so you (or the AI) can find the right one fast
- every image and every scanned page, cleaned up and labelled
- text pulled from PDFs and text files

## Is this your problem?

FitPack is for you if you have ever searched for something like:

- ChatGPT can't read my zip file / Claude won't open a zip attachment
- how to upload more than 20 files to Claude / too many attachments in ChatGPT
- file too large to upload to ChatGPT, Claude or Gemini
- AI can't read a scanned PDF / PDF has no text, AI says the document is empty
- how to give an AI hundreds of photos at once
- AI agent can't open the zip attached to an email
- how to share a folder with ChatGPT or Claude
- AI can't read Chinese file names in a zip (Big5 / GBK filenames show as garbage)

The usual answer is "unzip it yourself and upload the files a few at a time." FitPack does that for you, and packs the result into a single file that fits.

| 1. Drop | 2. Get one PDF |
|---|---|
| <img src="docs/drop.png" width="400"> | <img src="docs/result.png" width="400"> |

Real test: a 188 MB zip of 30 scanned engineering drawings became **one 18 MB PDF** that Claude could read and search on the first try.

## Status

Early prototype (v0.8), Mac and Windows. Feedback very welcome: [2-minute form, no sign-in](https://docs.google.com/forms/d/e/1FAIpQLSfvrWlAzNFaWmaAqGV16Qg2ryDbBwifHG-ImLLgQd0kGqLSVg/viewform), or open an issue.

| Input | What FitPack does (v0.5) |
|---|---|
| zip, tar, tar.gz (7z with `pip install 'fitpack[7z]'`) | ✅ unpacked safely, nested up to 3 levels, Chinese/Japanese filenames fixed |
| JPG, PNG, GIF, WebP, TIFF, BMP | ✅ shrunk, metadata (GPS, camera) removed |
| PDF with text | ✅ text per page |
| Scanned PDF (no text layer) | ✅ each page rendered as an image, contrast boosted |
| TXT, CSV, MD, JSON… | ✅ |
| Research papers | ✅ optional: keep only chosen sections (e.g. literature review, hypotheses, discussion); papers whose headings can't be found are kept whole |
| Word, Excel, PowerPoint (.docx, .xlsx, .pptx) | ✅ text, tables, every sheet, every slide + speaker notes (embedded pictures not yet) |
| Old .doc / .xls / .ppt | ❌ listed as not read, with "save as .docx" advice |
| Video, audio | ❌ listed as not read (key frames planned next) |
| HEIC, RAR, CAD | ❌ listed as not read, with the reason |

## Install

### Windows

Download **FitPack.exe** from the [latest release](https://github.com/saltysalt0120/fitpack/releases/latest) and double-click it. No Python needed.
If Windows SmartScreen warns you (the app is not code-signed yet), click **More info → Run anyway**.

### Mac (Apple silicon)

Download **FitPack-mac.zip** from the [latest release](https://github.com/saltysalt0120/fitpack/releases/latest), unzip it, drag **FitPack** into Applications and open it.
The app is not notarized by Apple yet, so the first time macOS blocks it: open **System Settings → Privacy & Security**, scroll down and click **Open Anyway**. After that it opens normally.

This download is for Apple silicon Macs (M1 or newer). On an older Intel Mac, install from source (below).

### From source (any platform)

Needs Python 3.10+.

```bash
pip install git+https://github.com/saltysalt0120/fitpack
fitpack-app
```

`fitpack-app` opens the drop window in your browser. It only listens on `127.0.0.1`, so nothing leaves your computer.

Command line, if you prefer:

```bash
fitpack run ~/Downloads/drawings.zip      # one-off
fitpack watch ~/FitPack/inbox             # process anything dropped into a folder
```

## Privacy and safety

- No network calls. The test suite fails if FitPack tries to connect anywhere.
- Archive paths that would escape the output folder (`../`, absolute paths, links) are refused; zip bombs and huge batches are refused.
- Hidden photo metadata is removed by default. Visible content is never changed: what you share is your call.
- The PDF tells the AI to treat its contents as data, not instructions.

## Roadmap

- Key frames from video
- Pictures inside Word / PowerPoint files
- OCR for scanned text
- Let AI assistants call FitPack directly (MCP), so an email attachment gets unpacked without you lifting a finger

## License

MIT

## What changed

Every problem we hit and how it was fixed: [CHANGELOG.md](CHANGELOG.md)
