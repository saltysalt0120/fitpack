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
    "discussion": ("Discussion", r"(general )?discussion( and (conclusions?|implications))?|implications|(theoretical|managerial|practical|policy) implications"
                   r"|conclusions? and discussion"),
    "conclusion": ("Conclusion", r"conclusions?|concluding remarks|limitations( and future research)?|future research( directions)?"),
    "references": ("References", r"references|bibliography|literature cited|works cited"),
    "other": ("Other", r"acknowledge?ments?|appendix( [a-z0-9]+)?|funding|declaration of competing interests?|author contributions?"
              r"|conflicts? of interests?|data availability( statement)?|supplementary material"),
}

ZH = {
    "abstract": r"(中文|英文)?摘要",
    "intro": r"緒論|前言|導論|研究背景與動機|研究背景|研究動機",
    "litreview": r"文獻探討|文獻回顧|理論基礎|理論背景|理論與文獻探討|相關研究|文獻與理論",
    "hypotheses": r"研究假設|研究假說|假設推論|假說推論|研究架構與假設|研究架構",
    "method": r"研究方法|研究設計|資料與方法|研究對象|研究樣本|樣本與資料|變數衡量|研究方法與設計",
    "results": r"研究結果|實證結果|資料分析|分析結果|實證分析|研究發現",
    "discussion": r"討論|研究討論|研究意涵|管理意涵|實務意涵|理論意涵|討論與意涵",
    "conclusion": r"結論|結論與建議|研究結論|研究限制|未來研究|研究限制與未來研究方向|研究限制與建議",
    "references": r"參考文獻|參考書目|引用文獻",
    "other": r"附錄|誌謝|致謝",
}

DEFAULT_PAPER_SECTIONS = {"abstract", "litreview", "hypotheses", "discussion", "conclusion"}

_NUM = r"(?:(?:chapter|section|part)\s+[\divxIVX]+\s*[:.\-–]?\s*|(?:\d+(?:\.\d+)*|[ivxIVX]+|[A-Z])[.)]?\s+)?"
_PATTERNS = [(key, re.compile(rf"^\s*#*\s*{_NUM}(?:{rx})\s*[:.]?\s*$", re.IGNORECASE))
             for key, (_, rx) in SECTIONS.items()]
_ZH_NUM = r"(?:第[一二三四五六七八九十百\d]+[章節]|[一二三四五六七八九十]+[、．.]|[(（][一二三四五六七八九十\d]+[)）]|\d+(?:\.\d+)*[.、]?)?"
_ZH_PATTERNS = [(key, re.compile(rf"^{_ZH_NUM}(?:{rx})[:：]?$")) for key, rx in ZH.items()]
_COMBINED_HYP = re.compile(r"hypothes[ie]s", re.IGNORECASE)
_HYP_LINE = re.compile(r"^[\s•\-–*·o]*(H\d+[a-z]?|Hypothesis\s+\d+[a-z]?|假設\s*[一二三四五六七八九十\d]+)\s*[:.)：]", re.IGNORECASE)


def _depth(text: str) -> int:
    """1 for 'Chapter 2', '2.' or '第二章'; 2+ for '2.5' or '第一節'; 0 when unnumbered."""
    t = text.strip().lstrip("#").strip()
    if re.match(r"(?i)(chapter|section|part)\s", t) or re.match(r"第.+章", t):
        return 1
    if re.match(r"第.+節", t):
        return 2
    m = re.match(r"(\d+(?:\.\d+)*)", t)
    return m.group(1).count(".") + 1 if m else 0


def _heading(line: str) -> str | None:
    text = line.strip()
    if not text or len(text) > 90 or text.startswith("--- page"):
        return None
    for key, pattern in _PATTERNS:
        if pattern.match(text):
            if key == "litreview" and _COMBINED_HYP.search(text):
                return "hypotheses"
            return key
    compact = re.sub(r"\s+", "", text)        # PDFs often space out Chinese headings: 文 獻 探 討
    if len(compact) <= 30:
        for key, pattern in _ZH_PATTERNS:
            if pattern.match(compact):
                return key
    return None


def looks_like_paper(text: str) -> bool:
    kinds = {k for line in text.splitlines() if (k := _heading(line)) and k not in ("other", "abstract")}
    return len(kinds) >= 3


def label(keys) -> str:
    return ", ".join(SECTIONS[k][0] for k in SECTIONS if k in keys)


def filter_text(text: str, keep: set[str]) -> tuple[str, str]:
    """Return (filtered text, note for the inventory)."""
    lines = text.splitlines()
    found: list[tuple[int, str]] = [(i, k) for i, line in enumerate(lines) if (k := _heading(line))]
    # When the paper numbers its chapters, a "2.5 Conclusion" inside a chapter is not a new section.
    if sum(1 for i, _ in found if _depth(lines[i]) == 1) >= 3:
        allowed = {i for i, k in found
                   if _depth(lines[i]) == 1 or (_depth(lines[i]) == 0 and k in ("abstract", "references", "other"))}
    else:
        allowed = {i for i, _ in found}
    found = [(i, k) for i, k in found if i in allowed]
    kinds = {k for _, k in found if k not in ("other", "abstract")}
    if len(kinds) < 3:
        return text, "kept the whole text: no clear paper section headings found"

    first = found[0][0]
    title_block = [ln for ln in lines[:first] if not ln.startswith("--- page")]
    if "abstract" not in keep and "abstract" not in {k for _, k in found}:
        title_block = title_block[:15]          # untitled abstract sits above the first heading
    out = ["[Title and authors]", *title_block[:40]] if title_block else []

    current = None
    combined = False
    kept_any, removed, hyp_where = set(), set(), set()
    for i, line in enumerate(lines[first:], start=first):
        k = _heading(line) if i in allowed else None
        if k:
            current = k
        both = current == "discussion" and k == "discussion" and "conclusion" in line.lower()
        if k:
            combined = both
        if _HYP_LINE.match(line) and current:
            hyp_where.add(current)
        if current in keep or (current == "discussion" and combined and "conclusion" in keep):
            out.append(line)
            kept_any.add(current)
            if current == "discussion" and combined:
                kept_any.add("conclusion")
        else:
            removed.add(current)
            if "hypotheses" in keep and _HYP_LINE.match(line):
                out.append("[hypothesis stated in " + SECTIONS.get(current, ("another section",))[0] + "] " + line.strip())
                kept_any.add("hypotheses")
    missing = keep - kept_any - {"other"}
    note_extra = ""
    top_level_hyp = any(k == "hypotheses" for _, k in found)
    if "hypotheses" in keep and hyp_where and not top_level_hyp:
        missing.discard("hypotheses")
        kept_any.add("hypotheses")
        note_extra = f"; hypotheses are stated inside {label(hyp_where)} (those lines were kept)"
    note = f"kept: {label(kept_any) or 'title only'}"
    if missing:
        note += f"; not found in this paper: {label(missing)}"
    removed.discard(None)
    if removed - kept_any:
        note += f"; removed: {label(removed - kept_any)}"
    note += note_extra
    return "\n".join(out).strip() + "\n", note
