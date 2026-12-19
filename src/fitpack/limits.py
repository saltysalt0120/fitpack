"""Safety and size limits. Conservative on purpose: the output must fit any AI."""

# Archives
MAX_ARCHIVE_DEPTH = 3            # archive inside archive inside archive
MAX_FILES_PER_BATCH = 5000
MAX_TOTAL_EXTRACTED_BYTES = 4 * 1024**3   # 4 GB across one batch
MAX_COMPRESSION_RATIO = 200      # per member; higher looks like a zip bomb

# Images
IMAGE_MAX_EDGE = 1600            # long edge in pixels after shrinking
IMAGE_JPEG_QUALITY = 85
SHEET_COLUMNS = 3
SHEET_ROWS = 3
SHEET_CELL = 520                 # pixels per thumbnail cell

# PDFs
PDF_PAGES_PER_PART = 100_000
PDF_MIN_CHARS_PER_PAGE = 25      # below this the PDF is probably scanned

# Text
TEXT_MAX_BYTES_PER_PART = 50_000_000

# Names of junk files that archives and OSes add; skipped and only counted
JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
JUNK_DIRS = {"__MACOSX"}
PDF_RENDER_MAX_PAGES = 30     # scanned PDFs: render at most this many pages as images
PDF_RENDER_MAX_EDGE = 2000    # drawings need more detail than photos
BUNDLE_MAX_PAGES = 90           # chat apps read PDFs up to ~100 pages in full
BUNDLE_MAX_BYTES = 25_000_000   # stay under ~30 MB upload limits
BUNDLE_MAX_TEXT_BYTES = 20_000_000  # one Markdown file holds ~ thousands of pages of text
FIGURE_PAGES_BATCH = 85        # figure pages for the whole batch, so it stays one PDF
FIGURE_RENDER_MAX_EDGE = 1400  # figures stay readable but lighter than scans
FIGURE_PAGES_MAX = 40          # text PDFs: at most this many figure pages added as images
