#!/usr/bin/env python3
"""OCR a scanned book (image files or a scanned PDF) into a Markdown manuscript.

Paid-tier counterpart of `extract_pdf.py` for books that have NO text layer.
Reuses the same token -> typeset pipeline as the EPUB/PDF extractors so the
output layout is identical.

Pipeline:
    scanned PDF  --[PyMuPDF render]-->  page images
    image files  ----------------------->  page images
    page images  --[RapidOCR]---------->  text
    text         --[block parser]------>  (h/p) tokens
    tokens       --[epub pipeline]----->  Obsidian manuscript

Dependencies (install once, only needed for the scan path):
    pip install rapidocr-onnxruntime onnxruntime pymupdf
    # rapidocr ships the ONNX models; pymupdf (fitz) renders scanned-PDF pages.
If a dependency is missing the script exits with a copy-paste install hint.

Usage:
    # scanned PDF
    python ocr_scan.py --pdf <scanned.pdf> --out <manuscript.md>
    # image files (photos / scans of pages)
    python ocr_scan.py --images p1.png p2.png --out <manuscript.md>
    # single image
    python ocr_scan.py --image page.png --out <manuscript.md>
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile

import extract_epub as epub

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
    # with a structural keyword. Real labels ("Chapter One", "第3章 起源")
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
    if re.match(r"^[0-9一二三四五六七八九十]+(?:[、.．]|[\u4e00-\u9fff])", s) and len(s) <= 30:
        return True
    return False


def text_to_tokens(text: str, lang: str) -> list[tuple[str, int, str]]:
    """Line-based parser: a short line that looks like a chapter/section label
    becomes an H1; other lines accumulate into the current paragraph.
    Robust against OCR output that lacks blank-line separation."""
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


def _require_pypdf():
    try:
        from pypdf import PdfReader
        return PdfReader
    except ImportError:
        print("ERROR: 缺 pypdf（用于判断 PDF 是否含文字层）。请安装：\n"
              "    python -m pip install pypdf", file=sys.stderr)
        raise SystemExit(2)


def _require_fitz():
    try:
        import fitz  # PyMuPDF
        return fitz
    except ImportError:
        print("ERROR: 扫描版 PDF 需要 PyMuPDF 渲染页面。请安装：\n"
              "    python -m pip install pymupdf", file=sys.stderr)
        raise SystemExit(2)


def _require_rapidocr():
    try:
        from rapidocr_onnxruntime import RapidOCR
        return RapidOCR
    except ImportError:
        print("ERROR: 缺 OCR 引擎 RapidOCR。请安装（模型较大，一次即可）：\n"
              "    python -m pip install rapidocr-onnxruntime onnxruntime", file=sys.stderr)
        raise SystemExit(2)


def pdf_pages(pdf_path: str) -> list[str]:
    """Render a scanned PDF to temporary PNG page images; return their paths."""
    fitz = _require_fitz()
    PdfReader = _require_pypdf()
    reader = PdfReader(pdf_path)
    # If the PDF actually has a text layer, don't OCR — point the user right.
    sample = 0
    for i, page in enumerate(reader.pages):
        if i >= 5:
            break
        try:
            sample += len((page.extract_text() or "").strip())
        except Exception:
            pass
    if sample > 30:
        print("WARN: 该 PDF 检测到文字层，无需 OCR。请用 extract_pdf.py 直提（更准更快）：\n"
              "    python extract_pdf.py --pdf <book.pdf> --out <manuscript.md>",
              file=sys.stderr)
        raise SystemExit(3)

    doc = fitz.open(pdf_path)
    tmp = tempfile.mkdtemp(prefix="steambook_ocr_")
    paths: list[str] = []
    for i, page in enumerate(doc):
        pix = page.get_pixmap(dpi=200)
        p = os.path.join(tmp, f"page-{i:04d}.png")
        pix.save(p)
        paths.append(p)
    doc.close()
    return paths


def ocr_pages(engine, image_paths: list[str]) -> list[tuple[str, str]]:
    """Run OCR on every image once, returning (path, text) pairs. Text is the
    newline-joined recognition result. We collect raw text first (before
    tokenising) so the language can be detected on the *whole* document and the
    correct word-joiner applied — otherwise an English scan tokenised under the
    zh joiner glues wrapped words ("was" + "broken" -> "wasbroken")."""
    out: list[tuple[str, str]] = []
    for p in image_paths:
        result, _ = engine(p)
        text = "\n".join(line[1] for line in result) if result else ""
        out.append((p, text))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="OCR a scanned book into a Markdown manuscript.")
    ap.add_argument("--pdf", help="path to a scanned .pdf (no text layer)")
    ap.add_argument("--image", help="a single image file (png/jpg)")
    ap.add_argument("--images", nargs="+", help="multiple image files")
    ap.add_argument("--out", required=True, help="output .md path")
    ap.add_argument("--lang", choices=["zh", "en", "auto"], default="auto")
    args = ap.parse_args()

    image_paths: list[str] = []
    if args.pdf:
        if not os.path.isfile(args.pdf):
            print(f"ERROR: PDF not found: {args.pdf}", file=sys.stderr)
            return 2
        image_paths = pdf_pages(args.pdf)
    elif args.images:
        image_paths = args.images
    elif args.image:
        image_paths = [args.image]
    else:
        print("ERROR: 必须指定 --pdf / --image / --images 之一。", file=sys.stderr)
        return 2

    for p in image_paths:
        if not os.path.isfile(p):
            print(f"ERROR: 文件不存在: {p}", file=sys.stderr)
            return 2

    RapidOCR = _require_rapidocr()
    engine = RapidOCR()

    # OCR everything once, then decide language on the whole document before
    # tokenising (see ocr_pages docstring for why this ordering matters).
    ocr_results = ocr_pages(engine, image_paths)
    raw_text = "\n".join(t for _, t in ocr_results)
    if not raw_text.strip():
        print("ERROR: OCR 未识别出任何文字，请检查图片清晰度或是否真的是扫描件。", file=sys.stderr)
        return 4

    lang = args.lang if args.lang != "auto" else (epub.detect_lang(raw_text) or "zh")

    tokens: list[tuple[str, int, str]] = []
    for _, t in ocr_results:
        if t:
            tokens.extend(text_to_tokens(t, lang))

    source_name = args.pdf or (image_paths[0] if image_paths else "扫描件")
    meta = {
        "title": os.path.splitext(os.path.basename(source_name))[0],
        "creator": "未知",
        "publisher": "未知",
        "date": "",
        "isbn": "",
        "translator": "",
        "subtitle": "",
        "source": "扫描版 OCR 识别（RapidOCR，非文字层直提）",
    }

    cleaned = epub.clean_tokens(tokens, lang, meta["title"], meta["creator"])
    cleaned = epub.strip_boilerplate(cleaned)
    promoted = epub.promote_chapters(cleaned)
    promoted = epub.drop_isolated_headings(promoted)
    fm, promoted = epub.harvest_front_matter(promoted, meta)
    for k, v in fm.items():
        if v and not meta.get(k):
            meta[k] = v
    meta["description"] = re.sub(r"\s+", " ", meta.get("description") or "").strip()

    n_headings = sum(1 for k, _, _ in promoted if k == "h")
    char_count = len("".join(t for _, _, t in promoted))
    extra = {"chapter_count": n_headings, "char_count": char_count}

    md = epub.build_markdown(meta, promoted, lang, extra)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(md)

    print(f"OK OCR 识别 {len(image_paths)} 页，得到 {len(promoted)} tokens, "
          f"{n_headings} headings, lang={lang}, chars={char_count}")
    print(f" -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
