"""Keep only chosen sections of research papers (e.g. literature review, hypotheses, discussion).

Works on plain text pulled from PDFs or Word files. It looks for section headings by
their usual names. If it cannot find enough headings, the paper is kept whole and the
inventory says so, so nothing disappears silently.
"""

from __future__ import annotations

import re

SECTIONS = {
    "abstract": ("Abstract", r"abstract|summary"),
    "intro": ("Introduction", r"introduction"),
    "litreview": ("Literature review", r"literature review|review of (the )?literature|theoretical (background|framework|foundations?)"
                  r"|theory|background|related (work|literature|research)|conceptual (framework|background|model)|prior (research|literature)"),
    "hypotheses": ("Hypotheses", r"hypothes[ie]s( development)?|(research|conceptual) model( and hypothes[ie]s)?"
                   r"|(theory|theoretical framework|theoretical development) and hypothes[ie]s|research (hypothes[ie]s|questions)"),
    "method": ("Method", r"methods?|methodology|research (design|method(ology)?)|materials and methods|data( and methods?)?"
               r"|data collection|sample( and data)?|measures?|empirical (setting|strategy)"),
    "results": ("Results", r"results?|findings|analys[ie]s( and results)?|empirical results"),
    "discussion": ("Discussion", r"(general )?discussion|implications|(theoretical|managerial|practical|policy) implications"),
    "conclusion": ("Conclusion", r"conclusions?|concluding remarks|limitations( and future research)?|future research( directions)?"),
    "references": ("References", r"references|bibliography|literature cited|works cited"),
    "other": ("Other", r"acknowledge?ments?|appendix( [a-z0-9]+)?|funding|declaration of competing interests?|author contributions?"
              r"|conflicts? of interests?|data availability( statement)?|supplementary material"),
}

DEFAULT_PAPER_SECTIONS = {"abstract", "litreview", "hypotheses", "discussion", "conclusion"}

_NUM = r"(?:(?:\d+(?:\.\d+)*|[ivxIVX]+|[A-Z])[.)]?\s+)?"
_PATTERNS = [(key, re.compile(rf"^\s*#*\s*{_NUM}(?:{rx})\s*[:.]?\s*$", re.IGNORECASE))
             for key, (_, rx) in SECTIONS.items()]
_COMBINED_HYP = re.compile(r"hypothes[ie]s", re.IGNORECASE)
_HYP_LINE = re.compile(r"^\s*(H\d+[a-z]?|Hypothesis\s+\d+[a-z]?)\s*[:.)]", re.IGNORECASE)


def _heading(line: str) -> str | None:
    text = line.strip()
    if not text or len(text) > 90 or text.startswith("--- page"):
        return None
    for key, pattern in _PATTERNS:
        if pattern.match(text):
            if key == "litreview" and _COMBINED_HYP.search(text):
                return "hypotheses"
            return key
    return None


def label(keys) -> str:
    return ", ".join(SECTIONS[k][0] for k in SECTIONS if k in keys)


def filter_text(text: str, keep: set[str]) -> tuple[str, str]:
    """Return (filtered text, note for the inventory)."""
    lines = text.splitlines()
    found: list[tuple[int, str]] = [(i, k) for i, line in enumerate(lines) if (k := _heading(line))]
    kinds = {k for _, k in found if k not in ("other", "abstract")}
    if len(kinds) < 2:
        return text, "kept the whole text: no clear paper section headings found"

    first = found[0][0]
    title_block = [ln for ln in lines[:first] if not ln.startswith("--- page")]
    if "abstract" not in keep and "abstract" not in {k for _, k in found}:
        title_block = title_block[:15]          # untitled abstract sits above the first heading
    out = ["[Title and authors]", *title_block[:40]] if title_block else []

    current = None
    kept_any, removed = set(), set()
    for i, line in enumerate(lines[first:], start=first):
        k = _heading(line)
        if k:
            current = k
        if current in keep:
            out.append(line)
            kept_any.add(current)
        else:
            removed.add(current)
            if "hypotheses" in keep and _HYP_LINE.match(line):
                out.append("[hypothesis stated in " + SECTIONS.get(current, ("another section",))[0] + "] " + line.strip())
                kept_any.add("hypotheses")
    missing = keep - kept_any - {"other"}
    note = f"kept: {label(kept_any) or 'title only'}"
    if missing:
        note += f"; not found in this paper: {label(missing)}"
    removed.discard(None)
    if removed - kept_any:
        note += f"; removed: {label(removed - kept_any)}"
    return "\n".join(out).strip() + "\n", note
