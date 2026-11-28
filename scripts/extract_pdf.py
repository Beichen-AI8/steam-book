#!/usr/bin/env python3
"""Extract the verbatim manuscript of a PDF (with a text layer) into Markdown.

This is the PDF counterpart of `extract_epub.py`. It reuses the same
token -> typeset pipeline (clean_tokens / promote_chapters / drop_isolated_headings
/ harvest_front_matter / build_markdown) so a PDF produces the *identical* Obsidian
manuscript layout as an EPUB.

Dependency: `pypdf` (pure Python, ~few MB).
    pip install pypdf
If pypdf is missing the script exits with a clear, copy-paste install hint.

Usage:
    python extract_pdf.py --pdf <book.pdf> --out <manuscript.md> [--lang zh|en|auto]

For scanned PDFs with NO text layer, use `ocr_scan.py` instead — this script
detects an empty text layer and tells you.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from typing import TYPE_CHECKING

# Reuse the proven EPUB pipeline so PDF and EPUB manuscripts are indistinguishable.
import extract_epub as epub

if TYPE_CHECKING:
    from pypdf import PdfReader


# --- chunk the PDF text into the (h / p) token stream ----------------------

# Chinese / numeric structural headings only. English structural keywords are
# handled separately by _is_en_heading because a bare "Part"/"Section"/...
# prefix is far too greedy (prose like "Part two explains ..." would match).
CH_HEADING_RE = re.compile(
    r"^(第[0-9零一二三四五六七八九十百千]+章"
    r"|序章|序言|前言|引言|后记|附录|尾声|致谢|跋"
    r"|第[0-9零一二三四五六七八九十百千]+节"
    r"|^\s*[0-9]+\s+[\u4e00-\u9fff])",
)

# English structural keywords that MAY introduce a heading.
EN_STRUCT = (
    "chapter", "part", "section", "appendix", "prologue",
    "epilogue", "preface", "introduction", "acknowledg",
)
# A designation that may legally follow the keyword: a number, a roman numeral,
# or a spelled-out ordinal (one..twenty).
EN_DESIG = re.compile(
    r"^(?:[0-9]+|[IVXLCDM]+|[A-Z]\w*|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty)\b",
    re.I,
)


def _is_en_heading(s: str) -> bool:
    """True only for genuine English structural headings such as
    'Chapter One', 'Part I', 'Section 3: The Data', 'Appendix A'.

    Prose that merely *starts* with a keyword -- 'Part two explains the method
    in', 'Section 3 covers the data below.', 'Introduction to the basics.' -- is
    rejected because the keyword is not followed by a terminal designation and a
    heading-shaped tail.
    """
    low = s.lower()
    for kw in EN_STRUCT:
        if not low.startswith(kw):
            continue
        rest = s[len(kw):].lstrip()
        m = EN_DESIG.match(rest)
        if not m:
            # A bare keyword heading ("Introduction" on its own line) only when
            # the line is short and contains nothing but the keyword.
            return len(s) <= 16 and rest.strip() == ""
        tail = rest[m.end():].lstrip()
        # Heading tail: empty, or ": - ." + title, or a capitalised title word.
        return bool(tail == "" or re.match(r"^[:\.\-–]\s*\S", tail) or re.match(r"^[A-Z]\S", tail))
    return False


def _is_short_heading(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 60:
        return False
    # A line ending in sentence punctuation is prose, not a heading. This kills
    # false positives like "Section 3 covers the data below." that merely start
    # with a structural keyword. Real chapter labels ("Chapter One", "第3章 起源")
    # almost never end with a period.
    if s[-1] in ".!?":
        return False
    if CH_HEADING_RE.match(s):
        return True
    if _is_en_heading(s):
        return True
    # English all-caps title-ish line (e.g. "CHAPTER ONE" / "THE BEGINNING")
    if s.isupper() and len(s) <= 40 and re.search(r"[A-Z]", s):
        return True
    # A short line without sentence punctuation is often a Chinese section label
    # ("一、导论", "二 起源").
    if re.match(r"^[0-9一二三四五六七八九十]+(?:[、.．]|[\u4e00-\u9fff])", s) and len(s) <= 30:
        return True
    return False


def pdf_to_tokens(text: str, lang: str) -> list[tuple[str, int, str]]:
    """Turn raw PDF page text into (kind, level, text) tokens.

    PDF text extraction has no notion of paragraphs, only visual lines, and many
    exporters do not emit blank lines between them. We therefore parse LINE by
    LINE (not by blank-line block): a short line that looks like a chapter /
    section label becomes an H1; every other line is accumulated into the current
    paragraph (collapsed: no space for Chinese, a space for English).
    """
    joiner = "" if lang == "zh" else " "
    tokens: list[tuple[str, int, str]] = []
    para: list[str] = []

    def flush() -> None:
        if para:
            joined = re.sub(r"\s+", " ", joiner.join(para)).strip()
            if joined:
                tokens.append(("p", 0, joined))
            para.clear()

    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            flush()
            continue
        if _is_short_heading(line):
            flush()
            tokens.append(("h", 1, line))
            continue
        para.append(line)
    flush()
    return tokens


def has_text_layer(reader: PdfReader) -> bool:
    """Heuristic: does the PDF carry a usable text layer?"""
    total = 0
    sample = 0
    for i, page in enumerate(reader.pages):
        if i >= 5:
            break
        try:
            t = page.extract_text() or ""
        except Exception:
            t = ""
        sample += len(t.strip())
        total += 1
    if total == 0:
        return False
    return sample > 30  # ~6 chars/page is enough to call it "has text"


def main() -> int:
    ap = argparse.ArgumentParser(description="Extract a PDF (text layer) into a Markdown manuscript.")
    ap.add_argument("--pdf", required=True, help="path to the .pdf file")
    ap.add_argument("--out", required=True, help="output .md path")
    ap.add_argument("--lang", choices=["zh", "en", "auto"], default="auto")
    args = ap.parse_args()

    if not os.path.isfile(args.pdf):
        print(f"ERROR: PDF not found: {args.pdf}", file=sys.stderr)
        return 2

    try:
        from pypdf import PdfReader
    except ImportError:
        print(
            "ERROR: 缺少依赖 pypdf。请先安装（一次即可）：\n"
            "    python -m pip install pypdf\n"
            "（这是 PDF 文字层提取所需的轻量库，约几 MB；用 python -m 确保装进当前解释器。）",
            file=sys.stderr,
        )
        return 2

    reader = PdfReader(args.pdf)
    if not has_text_layer(reader):
        print(
            "WARN: 该 PDF 未检测到文字层（可能是扫描版）。\n"
            "请改用 ocr_scan.py 走 OCR 识别：\n"
            "    python ocr_scan.py --pdf <book.pdf> --out <manuscript.md>",
            file=sys.stderr,
        )
        return 3

    # Peek the raw text FIRST so we can decide the language before tokenising.
    # The joiner depends on language (" " for en, "" for zh): if we tokenised an
    # English PDF under the "zh" joiner (the old --lang auto default), words on
    # wrapped visual lines would glue together ("was" + "broken" -> "wasbroken").
    raw_pages: list[str] = []
    for page in reader.pages:
        try:
            # "layout" mode keeps line / column breaks so chapter headings on
            # their own line survive; fall back to the default on old pypdf.
            try:
                raw = page.extract_text(extraction_mode="layout") or ""
            except TypeError:
                raw = page.extract_text() or ""
        except Exception:
            raw = ""
        if raw.strip():
            raw_pages.append(raw)

    lang = args.lang if args.lang != "auto" else (
        epub.detect_lang(" ".join(raw_pages)) or "zh")

    all_tokens: list[tuple[str, int, str]] = []
    for raw in raw_pages:
        all_tokens.extend(pdf_to_tokens(raw, lang))

    # metadata from the PDF info dict
    info = reader.metadata or {}
    pdf_title = (info.title or "").strip() if info else ""
    pdf_author = (info.author or "").strip() if info else ""

    meta = {
        "title": pdf_title or os.path.splitext(os.path.basename(args.pdf))[0],
        "creator": pdf_author or "未知",
        "publisher": "未知",
        "date": "",
        "isbn": "",
        "translator": "",
        "subtitle": "",
    }

    cleaned = epub.clean_tokens(all_tokens, lang, meta["title"], meta["creator"])
    cleaned = epub.strip_boilerplate(cleaned)
    promoted = epub.promote_chapters(cleaned)
    promoted = epub.drop_isolated_headings(promoted)
    fm, promoted = epub.harvest_front_matter(promoted, meta)
    for k, v in fm.items():
        if v and not meta.get(k):
            meta[k] = v
    meta["description"] = re.sub(r"\s+", " ", meta.get("description") or "").strip()
    meta["source"] = "PDF 文字层直提（pypdf，非 OCR）"

    n_headings = sum(1 for k, _, _ in promoted if k == "h")
    char_count = len("".join(t for _, _, t in promoted))
    extra = {"chapter_count": n_headings, "char_count": char_count}

    md = epub.build_markdown(meta, promoted, lang, extra)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(md)

    print(f"OK extracted {len(promoted)} tokens, {n_headings} headings, lang={lang}, "
          f"chars={char_count}")
    print(f" -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
