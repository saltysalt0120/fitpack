# Changelog: problems we hit and how we fixed them

FitPack was built in one day by testing it on real files and handing it to real people. Most of the problems below were found that way, not by guessing ahead.

| Version | Problem | Cause | Fix |
| --- | --- | --- | --- |
| 0.1 → 0.1.3 | 30 scanned drawings were all marked "can't read" | Scanned PDFs have no text layer; the first version only extracted text | Scanned pages are turned into images, with contrast boosted |
| 0.1 → 0.1.2 | The tidied folder still couldn't be dropped into an AI chat | Chats allow about 20 attachments per message; folders had dozens of files | Output is now a single file (later: one text file plus one PDF) |
| 0.1 → 0.2 | Install needed a terminal, results were in an odd place, no "done" message | The first version was command-line only | Desktop shortcut, Finder opens on finish, then a drag-and-drop window |
| 0.3 | Windows users had to install Python | FitPack is written in Python | GitHub Actions builds `FitPack.exe`; the workflow creates the release itself because tag pushes failed |
| 0.4 | Word, Excel and PowerPoint files were marked unreadable | Not supported yet | Text, tables, every sheet, every slide and speaker notes are extracted |
| 0.5 | Mac users needed Python; macOS blocked the first launch; no way to quit; double-clicking a running app did nothing | No paid signing; macOS keeps one copy of an app running | `FitPack.app` built by CI, "Open Anyway" steps in the README, a Quit button, the window reopens on every launch |
| 0.5.2 | Feedback required a GitHub account | Feedback link went to GitHub issues | No-sign-in feedback form |
| 0.6 | 29 papers came back as 8 PDFs | Text papers were also drawn as page images and hit the 90-page limit per PDF | Text goes into one Markdown file; the PDF only holds images and scans |
| 0.7 → 0.7.1 | Users wanted only some sections of a paper, and didn't notice the option | The option sat above the drop zone | Section picker (English and Chinese headings); after packing, FitPack offers it when it sees a paper |
| 0.7.1 | "Make a shorter version" produced an unreadable result | A suffix added to the file name hid the file type | The label goes on the folder name instead |
| 0.7.2 → 0.7.5 | After downloading a new version, the old one kept opening | The old version was still running in the background | A new version replaces the old one; if that fails it uses another port; "Check for updates" link |
| 0.7.3 | One paper became two .txt files, using up upload slots; the output folder was messy | Working text was split every 50 pages and sat next to the result | One file per document; working files moved to `details/` |
| 0.8 | Hypotheses reported "not found"; figures were lost; table text came out as `M i s s i o n`; page-number noise; results hard to find; originals copied every run | Hypotheses sat inside subsections; a text file can't hold figures; PDF extraction quirks; copying originals by default | Notes which sections hold the hypotheses (and keeps those lines); figure pages go into the PDF as images; spaced letters joined; page markers shortened to `[p. N]`; Download button and output-folder line; originals no longer copied (`--keep-originals` to opt in) |
| 0.8.1 | 29 papers with figures came back as two PDFs (33 MB) | v0.8 added up to 40 figure pages per paper; 29 papers needed about 200 pages, over the 90-page limit per PDF | The whole batch shares 85 figure pages, given out one page per paper per round so every paper gets some; figures are lighter (1400 px); the text file says how many were left out. Tested with 29 generated papers: one 86-page PDF (9.7 MB), or 59 pages (6.6 MB) with chosen sections |

**What we learned:** 11 of these 14 came from people using it on their own files. Testing on one real pile of files beat imagining ten scenarios.
