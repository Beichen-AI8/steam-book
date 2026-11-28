#!/usr/bin/env python3
"""Extract the verbatim manuscript of an EPUB into a structured Markdown file.

Zero third-party dependencies (Python standard library only). This is the
mechanical core that makes the `steam-book` skill runnable for any user
without a personal environment.

Usage:
    python extract_epub.py --epub <book.epub> --out <manuscript.md> [--lang zh|en|auto]

Behaviour:
    - Reads the OPF to recover title / author / publisher / date metadata.
    - Walks the spine in document order and strips XHTML to a token stream
      of (kind, level, text) where kind is "h" (heading from <h1>-<h4>) or
      "p" (paragraph / other block).
    - Chapter recovery is TWO-LAYERED:
        (1) Semantic <h1>-<h4> tags in the source are honoured first — this
            recovers books whose chapters are real headings (e.g. "<h3> 1 奥马哈").
        (2) A regex (CHAPTER_RE) promotes bare paragraph lines that look like
            chapter/section markers (e.g. "第3章", "Chapter 2") — for books
            that only mark chapters with plain text.
    - For bilingual books, `--lang zh` keeps CJK-majority blocks only,
      `--lang en` keeps Latin-majority blocks only (no mixed output).
    - Emits YAML frontmatter + a clickable TOC + chapter headings + body.
    - Cleans page numbers, repeated running headers, and split-word artifacts.
"""

from __future__ import annotations

import argparse
import html
import os
import re
import sys
import zipfile
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

import typeset
from typeset import fix_proper_names, normalize_heading, render_manuscript

# ---- language helpers -------------------------------------------------------

CJK_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
LATIN_RE = re.compile(r"[A-Za-z]")


def cjk_ratio(text: str) -> float:
    letters = [c for c in text if not c.isspace()]
    if not letters:
        return 0.0
    cjk = sum(1 for c in letters if CJK_RE.match(c))
    return cjk / len(letters)


def detect_lang(text: str) -> str:
    if cjk_ratio(text) > 0.2:
        return "zh"
    return "en"


# ---- XHTML -> token stream --------------------------------------------------

class EpubTextExtractor(HTMLParser):
    """Collect an ordered stream of (kind, level, text) tokens.

    kind is "h" for <h1>-<h4> headings, "p" for everything else that is
    visible prose. The stream preserves document order so downstream code can
    rebuild the chapter structure exactly as the source laid it out.
    """

    INVISIBLE = {"script", "style", "head", "nav", "title", "meta"}
    BLOCK_TAGS = {"p", "div", "li", "blockquote", "tr"}
    HEADING_TAGS = {"h1", "h2", "h3", "h4"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tokens: list[tuple[str, int, str]] = []
        self._buf = ""
        self._skip = 0
        self._in_heading = 0  # level of an open heading tag, 0 = none

    def _flush(self) -> None:
        line = re.sub(r"\s+", " ", self._buf).strip()
        if line:
            if self._in_heading:
                self.tokens.append(("h", self._in_heading, line))
                self._in_heading = 0
            else:
                self.tokens.append(("p", 0, line))
        self._buf = ""

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self.INVISIBLE:
            self._skip += 1
            return
        if tag in self.BLOCK_TAGS:
            self._flush()
        elif tag in self.HEADING_TAGS:
            self._flush()
            self._in_heading = int(tag[1])

    def handle_endtag(self, tag: str) -> None:
        if tag in self.INVISIBLE:
            if self._skip:
                self._skip -= 1
            return
        if tag in self.BLOCK_TAGS:
            self._flush()
        elif tag in self.HEADING_TAGS:
            self._flush()  # emits the heading token
        elif tag == "br":
            self._buf += "\n"

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self._buf += data


def parse_xhtml(raw: bytes) -> list[tuple[str, int, str]]:
    # decode with the document's declared encoding when present
    enc = "utf-8"
    m = re.search(rb"encoding=[\"']([^\"']+)[\"']", raw[:2000])
    if m:
        try:
            enc = m.group(1).decode("ascii")
        except Exception:
            pass
    try:
        text = raw.decode(enc, errors="replace")
    except (LookupError, UnicodeDecodeError):
        text = raw.decode("utf-8", errors="replace")

    parser = EpubTextExtractor()
    parser.feed(text)
    parser.close()
    return parser.tokens


# ---- OPF / container parsing -----------------------------------------------

def find_opf(zf: zipfile.ZipFile) -> str:
    try:
        container = zf.read("META-INF/container.xml")
    except KeyError:
        raise SystemExit("ERROR: META-INF/container.xml not found — not a valid EPUB")
    root = ET.fromstring(container)
    for elem in root.iter():
        if elem.tag.endswith("rootfile"):
            full = elem.get("full-path")
            if full:
                return full
    raise SystemExit("ERROR: OPF path not found in container.xml")


def parse_opf(zf: zipfile.ZipFile, opf_path: str) -> dict:
    raw = zf.read(opf_path)
    root = ET.fromstring(raw)
    meta = {"title": "", "creator": "", "publisher": "", "date": "", "isbn": "",
            "language": "", "subject": "", "description": "", "translator": ""}
    for md in root.iter():
        if md.tag.endswith("metadata"):
            for child in md:
                tag = child.tag.split("}")[-1]
                role = child.get("{http://www.idpf.org/2007/opf}role") or ""
                text = (child.text or "").strip()
                if tag == "title" and not meta["title"]:
                    meta["title"] = text
                elif tag == "creator" and not meta["creator"]:
                    meta["creator"] = text
                elif tag == "publisher" and not meta["publisher"]:
                    meta["publisher"] = text
                elif tag == "date" and not meta["date"]:
                    meta["date"] = text
                elif tag == "language" and not meta["language"]:
                    meta["language"] = text
                elif tag == "subject" and not meta["subject"]:
                    meta["subject"] = text
                elif tag == "description" and not meta["description"]:
                    meta["description"] = text
                elif tag == "contributor" and role in ("trl", "translator"):
                    meta["translator"] = text
                elif tag == "identifier" and not meta["isbn"]:
                    # calibre often stores ISBN in dc:identifier with a urn prefix
                    val = text
                    if val.lower().startswith("urn:isbn:"):
                        meta["isbn"] = val[9:]
                    elif re.fullmatch(r"[0-9\-Xx]{10,17}", val):
                        meta["isbn"] = val
    manifest = {}
    for man in root.iter():
        if man.tag.endswith("manifest"):
            for item in man:
                mid = item.get("id")
                href = item.get("href")
                if mid and href:
                    manifest[mid] = href
    spine = []
    for sp in root.iter():
        if sp.tag.endswith("spine"):
            for item in sp:
                if item.tag.endswith("itemref"):
                    ref = item.get("idref")
                    if ref and ref in manifest:
                        spine.append(manifest[ref])
    opf_dir = os.path.dirname(opf_path)
    spine = [os.path.normpath(os.path.join(opf_dir, s)).replace("\\", "/") for s in spine]
    return {"meta": meta, "spine": spine}


# ---- cleaning & chapter promotion ------------------------------------------

# ---- source-data decontamination ------------------------------------------
# Many Chinese EPUB files carry artefacts that are NOT part of the book:
#   1. pirate-site watermarks injected mid-sentence ("...而这次奇Qisuu.ｃom书，..."),
#   2. proper names written with "。" instead of "·" ("沃伦。巴菲特"),
#   3. footnote markers glued into the middle of a sentence.
# These corrupt the verbatim manuscript, so they are cleaned here.

WATERMARK_PATTERNS = [
    re.compile(r"奇书网Jar电子书下载乐园\s*\+\s*[ＱQ]?[iI][ＳS]uu\.?[ＣC][oO][mM]"),
    re.compile(r"[qQ][iI]书[-－—]?奇书[-－—]?齐书"),
    re.compile(r"奇[Qq][iI][sS]uu\.?[ｃc][oO][mM]书"),
    re.compile(r"电子书下载乐园"),
    re.compile(r"Jar电子书"),
    re.compile(r"奇书网"),
]


# Inline footnote markers (① etc.) are preserved verbatim.
# An earlier "inline footnote downgrade" regex tried to strip a glued note
# body, but its lookahead only required the next char to be a Han character,
# which holds almost everywhere in Chinese prose. The non-greedy match
# therefore deleted 4+ *body* characters instead of the note. Fidelity is a
# hard promise of this skill: never delete text that cannot be positively
# identified as a footnote.


def decontaminate(text: str) -> str:
    """Remove pirate watermarks and repair mangled proper names."""
    for pat in WATERMARK_PATTERNS:
        text = pat.sub("", text)
    text = fix_proper_names(text)
    return text


PAGE_RE = re.compile(r"^\s*第\s*\d+\s*页\s*$")
NUM_ONLY_RE = re.compile(r"^\s*\d{1,4}\s*$")
HEADER_RE = re.compile(r"[\u3000\s]*[（(]?\s*(本书由|本文件由|azw|kindle|豆瓣|制作|校对|转载|禁用于|版权所有).*$", re.I)

# Only positively-identifiable ASCII boilerplate may be dropped. A low CJK
# ratio alone is NOT a reason to delete a paragraph: annual-return rows such
# as "1957：＋10.4%-8.4%" are real content, and the old `cjk_ratio < 0.3`
# rule lost 10 of them in a real Buffett biography.
_ASCII_NOISE_RE = re.compile(
    r"^(?:https?://|www\.|\S+@\S+\.\S+|ISBN[\s:：]*[0-9\-Xx]+|"
    r"Copyright\b|All rights reserved\b|Project Gutenberg\b|"
    r"\{\{|\}\}|\[\[|<[^>]+>|[-=*_~]{4,}|[※◆●■★☆]{3,})",
    re.I,
)


def is_ascii_noise(text: str) -> bool:
    """Drop only clearly-identifiable ASCII boilerplate, never real content.

    Numeric rows (digits plus %, +/-, full-width plus, etc.) are preserved
    even when they contain almost no Han characters.
    """
    s = text.strip()
    if not s or cjk_ratio(s) > 0.05:
        return False
    # Explicit boilerplate markers win first (ISBN / URL / copyright lines),
    # otherwise a numeric data row must be kept.
    if _ASCII_NOISE_RE.match(s):
        return True
    if re.search(r"\d", s) and re.search(r"[%％＋+\-—–~＝=]", s):
        return False  # a numeric/data row is content, not noise
    return False


def clean_tokens(tokens: list[tuple[str, int, str]], lang: str,
                 title: str = "", creator: str = "") -> list[tuple[str, int, str]]:
    """Drop noise, apply bilingual filter, and remove cover title/author echoes.

    Headings (kind "h") pass through (only the cover title/author duplicates
    are stripped); paragraphs (kind "p") get the full noise treatment.
    """
    out: list[tuple[str, int, str]] = []
    seen_header: set[str] = set()
    norm_title = re.sub(r"\s+", "", title or "")
    norm_author = re.sub(r"\s+", "", creator or "")
    for kind, level, text in tokens:
        text = html.unescape(text)
        text = decontaminate(text)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        if kind == "h":
            # skip a heading that merely echoes the book title or author
            if re.sub(r"\s+", "", text) in (norm_title, norm_author):
                continue
            out.append((kind, level, text))
            continue
        # paragraph-level cleaning
        if PAGE_RE.match(text) or NUM_ONLY_RE.match(text):
            continue
        if HEADER_RE.match(text):
            continue
        if lang == "zh" and is_ascii_noise(text):
            continue
        if lang == "en" and cjk_ratio(text) > 0.1:
            continue
        if len(text) < 40 and text in seen_header:
            continue
        if len(text) < 40:
            seen_header.add(text)
        out.append(("p", 0, text))
    return out


CHAPTER_RE = re.compile(
    r"^(第[0-9零一二三四五六七八九十百千]+章"
    r"|序章|序言|前言|引言|后记|附录|尾声|致谢|跋"
    r"|第[0-9零一二三四五六七八九十百千]+节"
    r"|Chapter|Part|Prologue|Epilogue|Introduction|Preface|Appendix|"
    r"Acknowledg|Section"
    r"|^\s*[0-9]+\s+[\u4e00-\u9fff])",
    re.I,
)

# CHAPTER_RE is deliberately a *prefix* signal (harvest_front_matter also uses
# it). Promoting on that signal alone turns short prose such as
# "第二章的正文内容……" or "Chapter two explains ..." into a bogus H1.
_CN_NUM = r"[0-9零一二三四五六七八九十百千]"
_CN_CHAPTER_RE = re.compile(rf"^第{_CN_NUM}+[章节]")
_CN_BARE_RE = re.compile(r"^(?:序章|序言|前言|引言|后记|附录|尾声|致谢|跋)")
_CN_DIGIT_RE = re.compile(r"^\s*[0-9]+\s+[\u4e00-\u9fff]")
_EN_STRUCT = (
    "chapter", "part", "section", "appendix", "prologue",
    "epilogue", "preface", "introduction", "acknowledg",
)
_EN_DESIG = re.compile(
    r"^(?:[0-9]+|[IVXLCDM]+|[A-Z]\w*|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty)\b",
    re.I,
)
_SENTENCE_END = "。！？；.!?"


def _is_en_heading(s: str) -> bool:
    """Genuine English structural headings only.

    Prose that merely starts with a keyword is rejected: the keyword must be
    followed by a terminal designation and a heading-shaped tail.
    """
    low = s.lower()
    for kw in _EN_STRUCT:
        if not low.startswith(kw):
            continue
        rest = s[len(kw):].lstrip()
        m = _EN_DESIG.match(rest)
        if not m:
            return len(s) <= 16 and rest.strip() == ""
        tail = rest[m.end():].lstrip()
        return bool(tail == "" or re.match(r"^[:\.\-–]\s*\S", tail) or re.match(r"^[A-Z]\S", tail))
    return False


def is_chapter_heading(text: str) -> bool:
    """Classify a bare paragraph as a chapter heading (not prose).

    Rules: short, no sentence-final punctuation, CHAPTER_RE prefix signal;
    Chinese labels must terminate at the label or be followed by whitespace;
    English labels go through _is_en_heading; digit labels reject clause marks.
    """
    s = text.strip()
    if not s or len(s) > 50 or s[-1] in _SENTENCE_END:
        return False
    if not CHAPTER_RE.match(s):
        return False

    m = _CN_CHAPTER_RE.match(s) or _CN_BARE_RE.match(s)
    if m:
        rest = s[m.end():]
        return rest == "" or rest[0].isspace()

    if _CN_DIGIT_RE.match(s):
        # "1985 年巴菲特买入了可口可乐" / "3.14 是圆周率的近似值" are
        # narrative sentences, not numbered section titles.
        if len(s) > 20 or re.search(r"[年月日%％，,；;。！？：:、]", s):
            return False
        tail = re.sub(r"^\s*[0-9]+\s+", "", s)
        if re.search(r"(是|有|在|把|被|了|着|认为|指出|表示|买入|卖出|下跌|上涨|约为|大约|的近似)", tail):
            return False
        return True

    if re.match(r"[A-Za-z]", s):
        return _is_en_heading(s)

    return True


def promote_chapters(tokens: list[tuple[str, int, str]]) -> list[tuple[str, int, str]]:
    """Promote bare paragraph lines that are genuine chapter/section markers.

    Fallback layer for books without semantic <h*> tags; strict classification
    prevents short prose from being lifted into the table of contents.
    """
    out: list[tuple[str, int, str]] = []
    for kind, level, text in tokens:
        if kind == "p" and is_chapter_heading(text):
            out.append(("h", 1, text))
        else:
            out.append((kind, level, text))
    return out


# ---- boilerplate & table-of-contents pages ----------------------------------
# Two kinds of noise that appear between the real chapters:
#
#   1. A table-of-contents page: a run of headings with no prose between
#      them. Those are links to the chapters, not the chapters themselves.
#   2. Project Gutenberg style licence boilerplate: "*** START OF ... ***"
#      and "*** END OF ... ***" markers, plus the licence page before them.

START_MARKER_RE = re.compile(r"^\*\*\*\s*START OF (?:THE )?(.*?)\s*\*\*\*\s*$", re.I)
END_MARKER_RE = re.compile(r"^\*\*\*\s*END OF (?:THE )?(.*?)\s*\*\*\*\s*$", re.I)


def strip_boilerplate(tokens: list[tuple[str, int, str]]) -> list[tuple[str, int, str]]:
    """Drop the licence page and everything outside the START/END markers."""
    start = None
    end = None
    for i, (kind, _, text) in enumerate(tokens):
        s = text.strip()
        if start is None and START_MARKER_RE.match(s):
            start = i + 1
        elif start is not None and END_MARKER_RE.match(s):
            end = i
            break
    if start is None:
        return tokens
    if end is None:
        end = len(tokens)
    return tokens[start:end]


def drop_isolated_headings(tokens: list[tuple[str, int, str]]) -> list[tuple[str, int, str]]:
    """Remove table-of-contents entries.

    A heading immediately followed by another heading carries no prose of its
    own — it is a link in the book's table of contents, not a chapter.

    The last heading of such a run IS kept: it introduces the first block of
    real text. A run of length 1 (a heading followed by another heading that
    is itself followed by prose) is kept entirely, because that is the normal
    "title page then chapter one" shape.
    """
    n = len(tokens)
    drop: set[int] = set()
    i = 0
    while i < n:
        if tokens[i][0] != "h":
            i += 1
            continue
        j = i
        while j < n and tokens[j][0] == "h":
            j += 1
        run = list(range(i, j))
        # only a run of three or more headings is a table of contents;
        # two headings in a row is the ordinary title-page shape.
        if len(run) >= 3:
            drop.update(run[:-1])
        i = j
    if not drop:
        return tokens
    return [(k, l, t) for i, (k, l, t) in enumerate(tokens) if i not in drop]


# Typography lives in the shared `typeset` module (normalize_heading /
# format_paragraph) so EPUB, PDF and OCR manuscripts look identical.


# ---- front-matter harvesting -------------------------------------------------
# Chinese EPUBs typically carry their bibliographic data in the front matter
# rather than in the OPF metadata: a title page (副标题 / 作者 / 译者 / 出版社)
# and a blurb page (简介). Harvesting them makes the YAML frontmatter complete
# without inventing anything.

SUBTITLE_HEADING_RE = re.compile(r"^(.+?)\s*[《(]\s*(.+?)\s*[》)]\s*$")
LABELLED_RE = re.compile(
    r"^\s*(作者|原作者|译者|校译|出版社|出版|出版时间|出版日期|ISBN|字数|责任编辑)"
    r"\s*[:：]\s*(.+?)\s*$"
)
BLURB_MARKERS = {"简介", "内容简介", "书籍简介", "内容提要", "作者简介"}


def harvest_front_matter(tokens: list[tuple[str, int, str]],
                         meta: dict) -> tuple[dict, list[tuple[str, int, str]]]:
    """Extract subtitle / translator / blurb from the front matter.

    Returns (metadata_updates, tokens_without_front_matter). Nothing is
    invented — a field that the file does not state is simply left out.
    """
    updates: dict = {}
    kept: list[tuple[str, int, str]] = []

    # 1. blurb: a paragraph whose text is exactly a blurb marker, followed by
    #    prose paragraphs up to the next heading.
    i = 0
    n = len(tokens)
    while i < n:
        kind, level, text = tokens[i]
        if kind == "p" and text.strip() in BLURB_MARKERS:
            j = i + 1
            blurb: list[str] = []
            while j < n and tokens[j][0] == "p":
                t = tokens[j][2].strip()
                if t:
                    blurb.append(t)
                j += 1
            if blurb:
                updates.setdefault("description", " ".join(blurb))
            # skip the whole blurb block
            i = j
            continue
        kept.append((kind, level, text))
        i += 1

    tokens = kept

    # 2. labelled lines and subtitle headings
    #
    # The front matter is everything BEFORE the first real chapter. A cover
    # page typically repeats the title and the author as headings; the title
    # page may carry a "副标题：《正书名》" heading. The former are dropped,
    # the latter is kept in the body and mined for the subtitle.
    first_chapter = None
    for i, (k, _, t) in enumerate(tokens):
        if k == "h" and CHAPTER_RE.match(t):
            first_chapter = i
            break
    if first_chapter is None:
        first_chapter = len(tokens)

    kept = []
    for idx, (kind, level, text) in enumerate(tokens):
        if kind == "h":
            if idx < first_chapter:
                # inside the front matter
                m = SUBTITLE_HEADING_RE.match(text)
                if m:
                    sub = m.group(1).strip().rstrip("：:").strip()
                    if sub and len(sub) <= 40 and not updates.get("subtitle"):
                        updates["subtitle"] = sub
                    # keep the title-page heading in the body
                else:
                    # a cover-page echo of the title or the author
                    continue
        if kind == "p":
            m = LABELLED_RE.match(text)
            if m:
                label, value = m.group(1), m.group(2).strip()
                if value:
                    # The line is mined for metadata but KEPT in the body —
                    # the title page is part of the book.
                    if label in ("作者", "原作者") and not updates.get("creator"):
                        updates["creator"] = fix_proper_names(value)
                    elif label in ("译者", "校译") and not updates.get("translator"):
                        updates["translator"] = value
                    elif label == "出版社" and not updates.get("publisher"):
                        updates["publisher"] = value
                    elif label in ("出版时间", "出版日期") and not updates.get("date"):
                        updates["date"] = value
                    elif label == "ISBN" and not updates.get("isbn"):
                        updates["isbn"] = value
        kept.append((kind, level, text))

    return updates, kept


def build_markdown(meta: dict, tokens: list[tuple[str, int, str]], lang: str,
                   extra: dict | None = None) -> str:
    """Render the token stream into the reference manuscript layout.

    Delegates the typography rules to the shared `typeset` module so that
    every manuscript source (EPUB / PDF / OCR) produces an identical layout.
    """
    extra = extra or {}
    blocks: list[tuple[str, str]] = []
    chapter_titles: list[str] = []
    for kind, level, text in tokens:
        if kind == "h":
            norm = normalize_heading(text)
            blocks.append(("h", norm))
            chapter_titles.append(norm)
        else:
            blocks.append(("p", text))

    render_meta = dict(meta)
    render_meta["lang"] = lang
    render_meta.setdefault("source", "EPUB 文字层直提（零依赖脚本，非 OCR）")
    return render_manuscript(render_meta, blocks, chapter_titles, extra)


def main() -> int:
    ap = argparse.ArgumentParser(description="Extract an EPUB into a Markdown manuscript.")
    ap.add_argument("--epub", required=True, help="path to the .epub file")
    ap.add_argument("--out", required=True, help="output .md path")
    ap.add_argument("--lang", choices=["zh", "en", "auto"], default="auto")
    ap.add_argument("--title", default=None)
    ap.add_argument("--author", default=None)
    ap.add_argument("--publisher", default=None)
    ap.add_argument("--date", default=None)
    args = ap.parse_args()

    if not os.path.isfile(args.epub):
        print(f"ERROR: EPUB not found: {args.epub}", file=sys.stderr)
        return 2

    with zipfile.ZipFile(args.epub) as zf:
        opf_path = find_opf(zf)
        info = parse_opf(zf, opf_path)
        all_tokens: list[tuple[str, int, str]] = []
        for href in info["spine"]:
            try:
                raw = zf.read(href)
            except KeyError:
                continue
            all_tokens.extend(parse_xhtml(raw))

    lang = args.lang if args.lang != "auto" else detect_lang(
        " ".join(t for _, _, t in all_tokens))
    meta = info["meta"]
    final_meta = {
        "title": args.title or meta["title"],
        "creator": args.author or meta["creator"],
        "publisher": args.publisher or meta["publisher"],
        "date": args.date or meta["date"],
        "isbn": meta.get("isbn", ""),
        "translator": "",
        "subtitle": "",
    }

    cleaned = clean_tokens(all_tokens, lang, final_meta["title"], final_meta["creator"])
    cleaned = strip_boilerplate(cleaned)
    promoted = promote_chapters(cleaned)
    promoted = drop_isolated_headings(promoted)

    # Harvest the front matter (title page / blurb) before rendering.
    fm, promoted = harvest_front_matter(promoted, final_meta)
    for k, v in fm.items():
        if v and not final_meta.get(k):
            final_meta[k] = v
    # A publisher like "epub掌上书苑" is a converter stamp, not a real
    # publisher — flag it instead of presenting it as bibliographic data.
    if re.search(r"掌[上]?书苑|cnepub|epubBuilder|电子书下载|静\s*读\s*吧|读\s*书\s*吧",
                  final_meta.get("publisher") or "", re.I):
        final_meta["publisher"] = "未知（epub 无版权页文本，此为转码站标识）"
    # Normalise an ISO timestamp to a plain date.
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T[\d:.]+\+?[\d:]*", final_meta.get("date") or ""):
        final_meta["date"] = final_meta["date"][:10]
    # The blurb is front-matter prose, not book content: keep it in YAML only.
    final_meta["description"] = re.sub(r"\s+", " ", final_meta.get("description") or "").strip()

    n_headings = sum(1 for k, _, _ in promoted if k == "h")
    char_count = len("".join(t for _, _, t in promoted))
    extra = {"chapter_count": n_headings, "char_count": char_count}

    md = build_markdown(final_meta, promoted, lang, extra)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(md)

    print(f"OK extracted {len(promoted)} tokens, {n_headings} headings, lang={lang}, "
          f"chars={len(''.join(t for _, _, t in promoted))}")
    print(f" -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
