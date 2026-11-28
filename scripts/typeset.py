#!/usr/bin/env python3
"""Typesetting core for `steam-book`.

Shared by every manuscript source (EPUB, PDF, OCR). Zero dependencies.

The output contract is an Obsidian-native Markdown manuscript:

    ---
    书名 / 副标题 / 作者 / 译者 / 出版社 / 出版时间 / ISBN /
    内容简介 / 提取方式 / 字数 / 章节数 / 排版 / 语言
    ---

    # 目录

    - [[#章节标题|章节标题]]
    ...

    # 章节标题

    　　正文段落首行缩进两全角空格，段落之间空行。

Rules that matter:
  * The TOC is a FLAT list of Obsidian internal links. A nested list renders
    as a code block inside Obsidian and every link breaks.
  * Every chapter is H1, so the outline stays one level deep.
  * Prose paragraphs carry a first-line indent of two ideographic spaces.
"""

from __future__ import annotations

import re

INDENT = "　　"  # two ideographic spaces

# --- heading normalisation ---------------------------------------------------

CHAPTER_NUM_RE = re.compile(r"^(\d{1,3})\s*(\S.*)$")
# "CHAPTER I.Down the Rabbit-Hole" -> "CHAPTER I. Down the Rabbit-Hole"
ROMAN_CHAPTER_RE = re.compile(
    r"^(CHAPTER|PART|BOOK)\s+([IVXLC]+)\s*\.?\s*(\S.*)$", re.I)


def normalize_heading(text: str) -> str:
    """Normalise a chapter title to the canonical form.

    "1奥马哈"                    -> "1 奥马哈"
    "10回到华盛顿"               -> "10 回到华盛顿"
    "CHAPTER I.Down the Rabbit"  -> "CHAPTER I. Down the Rabbit"
    """
    s = text.strip()
    m = ROMAN_CHAPTER_RE.match(s)
    if m:
        kind, roman, rest = m.group(1), m.group(2), m.group(3)
        rest = rest.strip()
        # "CHAPTER I" alone keeps no trailing dot; "CHAPTER I. Title" keeps it
        return f"{kind} {roman}. {rest}" if rest else f"{kind} {roman}"
    m = CHAPTER_NUM_RE.match(s)
    if m and not s.startswith("第"):
        num, rest = m.group(1), m.group(2)
        if not rest[0].isdigit():
            return f"{num} {rest.strip()}"
    return s


def heading_key(text: str) -> str:
    """A comparison key that ignores spacing and punctuation differences.

    "CHAPTER I.Down the Rabbit-Hole" and "CHAPTER I. Down the Rabbit-Hole"
    must collapse to one chapter — some EPUBs ship the title twice (table of
    contents page plus the real chapter page).
    """
    s = text.strip().lower()
    s = re.sub(r"[\s　]+", "", s)
    s = re.sub(r"[·・.、,，:：;；!！?？'\"'\"“”‘’()（）\[\]【】《》<>—\-–_/\\]", "", s)
    return s


def dedupe_chapters(titles: list[str]) -> list[str]:
    """Drop chapters that repeat an earlier one, ignoring spacing differences."""
    seen: set[str] = set()
    out: list[str] = []
    for t in titles:
        k = heading_key(t)
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(t)
    return out


# --- paragraph formatting ----------------------------------------------------

def is_paragraph(text: str) -> bool:
    """A prose paragraph gets the first-line indent.

    Excluded: list items, block quotes, headings, code fences, tables,
    horizontal rules — indenting those would break Markdown rendering.
    """
    s = text.strip()
    if not s:
        return False
    if s.startswith("#"):
        return False
    if s.startswith(("|", "```", ">", "---", "***", "___")):
        return False
    if re.match(r"^[-*+]\s", s):
        return False
    if re.match(r"^\d+[.)]\s", s):
        return False
    return True


def format_paragraph(text: str, lang: str = "zh") -> str:
    """Indent a prose paragraph.

    Chinese manuscripts use two ideographic spaces (the Obsidian convention
    for a first-line indent). English manuscripts use nothing — a leading
    space there is invisible and just looks like a typo.
    """
    if lang != "zh":
        return text.strip() if is_paragraph(text) else text
    return INDENT + text.strip() if is_paragraph(text) else text


# --- YAML --------------------------------------------------------------------

# Proper names whose separator a converter mangled into a full stop or a
# half-width dot ("沃伦。巴菲特" / "沃伦.巴菲特"). Only listed names are
# touched, so ordinary sentence periods are never altered.
NAME_FIXES = {
    "沃伦。巴菲特": "沃伦·巴菲特", "伯克希尔。哈撒韦": "伯克希尔·哈撒韦",
    "本。格雷厄姆": "本·格雷厄姆", "查理。芒格": "查理·芒格",
    "道。琼斯": "道·琼斯", "罗杰。洛文斯坦": "罗杰·洛文斯坦",
    "霍华德。巴菲特": "霍华德·巴菲特", "亚当。斯密": "亚当·斯密",
    "比尔。盖茨": "比尔·盖茨", "杰克。亚历山大": "杰克·亚历山大",
    "彼得。林奇": "彼得·林奇", "唐纳德。马奇耐尔": "唐纳德·马奇耐尔",
    "罗伯特。肯尼迪": "罗伯特·肯尼迪", "欧文。费舍尔": "欧文·费舍尔",
    "山姆。沃尔顿": "山姆·沃尔顿", "安德鲁。卡内基": "安德鲁·卡内基",
    "理查德。尼克松": "理查德·尼克松", "维克多。鲍姆加特纳": "维克多·鲍姆加特纳",
    "约翰。肯尼思。加尔布雷斯": "约翰·肯尼思·加尔布雷斯",
    "马克。麦考尔": "马克·麦考尔", "卡尔。施皮尔弗格": "卡尔·施皮尔弗格",
    "马歇尔。韦尔斯": "马歇尔·韦尔斯", "威廉。拉姆齐": "威廉·拉姆齐",
    "罗伯特。弗莱厄蒂": "罗伯特·弗莱厄蒂", "唐。莫内恩": "唐·莫内恩",
    "比尔。布朗": "比尔·布朗", "沃尔特。施洛斯": "沃尔特·施洛斯",
    "阿济特。加因": "阿济特·加因", "摩根。斯坦利": "摩根·斯坦利",
    "乔尼。斯巴克曼": "乔尼·斯巴克曼", "斯坦。利普希": "斯坦·利普希",
    "凯瑟琳。格雷厄姆": "凯瑟琳·格雷厄姆", "苏珊。汤普森": "苏珊·汤普森",
    "埃德温。戴维斯": "埃德温·戴维斯", "休。巴特勒": "休·巴特勒",
    "保罗。A。萨缪尔森": "保罗·A·萨缪尔森", "杰拉德。M。洛布": "杰拉德·M·洛布",
    "迈克尔。米尔肯": "迈克尔·米尔肯", "巴菲特。斯克莱尼卡": "巴菲特·斯克莱尼卡",
    "乔治。斯克莱尼卡": "乔治·斯克莱尼卡", "沃其泰尔。利普顿": "沃其泰尔·利普顿",
    "约翰。D。洛克菲勒": "约翰·D·洛克菲勒", "尼克拉斯。F。布拉迪": "尼古拉斯·F·布拉迪",
    "理查德。布莱顿": "理查德·布莱顿", "唐。吉诃德": "唐·吉诃德",
    "斯坦。利普西": "斯坦·利普西", "凯斯。戴维斯": "凯斯·戴维斯",
    "本杰明。格雷厄姆": "本杰明·格雷厄姆", "戴维。多德": "戴维·多德",
    "托马斯。盖克": "托马斯·盖克", "格雷厄姆。巴菲特": "格雷厄姆·巴菲特",
    "沃伦。艾萨克森": "沃尔特·艾萨克森",
}


def fix_proper_names(text: str) -> str:
    """Repair proper names written with a full stop or half-width dot."""
    if not text:
        return text
    for wrong, right in NAME_FIXES.items():
        if wrong in text:
            text = text.replace(wrong, right)
    for wrong, right in NAME_FIXES.items():
        half = wrong.replace("。", ".")
        if half in text:
            text = text.replace(half, right)
    return text


def build_yaml(meta: dict, extra: dict | None = None) -> list[str]:
    """Render the YAML frontmatter block (without the --- fences)."""
    extra = extra or {}
    lang = meta.get("lang", "zh")
    lines = [
        "---",
        f"书名: {meta.get('title') or '未知'}",
    ]
    if meta.get("subtitle"):
        lines.append(f"副标题: {fix_proper_names(meta['subtitle'])}")
    lines.append(f"作者: {fix_proper_names(meta.get('creator') or '未知')}")
    if meta.get("translator"):
        lines.append(f"译者: {meta['translator']}")
    lines.append(f"出版社: {meta.get('publisher') or '未知'}")
    lines.append(f"出版时间: {meta.get('date') or '未知'}")
    if meta.get("isbn"):
        lines.append(f"ISBN: {meta['isbn']}")
    if meta.get("description"):
        lines.append(f"内容简介: {meta['description']}")
    lines.append(f"提取方式: {meta.get('source') or 'EPUB 文字层直提（零依赖脚本，非 OCR）'}")
    lines.append(f"字数: {extra.get('char_count', 0)}")
    lines.append(f"章节数: {extra.get('chapter_count', 0)}")
    lines.append("排版: 段首两全角空格缩进、段落间空行；YAML 头 + 目录双链锚点导航")
    lines.append(f"语言: {'中文' if lang == 'zh' else '英文'}")
    lines.append("---")
    return lines


# --- TOC ---------------------------------------------------------------------

def build_toc(chapter_titles: list[str]) -> list[str]:
    """A flat Obsidian-link list. Never nested — nesting breaks rendering."""
    lines = ["# 目录", ""]
    seen: set[str] = set()
    for t in dedupe_chapters(chapter_titles):
        if not t:
            continue
        k = heading_key(t)
        if k in seen:
            continue
        seen.add(k)
        lines.append(f"- [[#{t}|{t}]]")
    lines.append("")
    return lines


# --- full assembly -----------------------------------------------------------

def render_manuscript(meta: dict,
                       blocks: list[tuple[str, str]],
                       chapter_titles: list[str],
                       extra: dict | None = None) -> str:
    """Assemble the final manuscript.

    blocks are (kind, text) pairs where kind is "h" (heading) or "p"
    (paragraph). chapter_titles drives the TOC and must be the normalised
    heading texts in document order.
    """
    lines: list[str] = []
    lines.extend(build_yaml(meta, extra))
    lines.append("")
    lines.extend(build_toc(chapter_titles))
    lang = meta.get("lang", "zh")
    seen_headings: set[str] = set()
    for kind, text in blocks:
        if kind == "h":
            norm = normalize_heading(text)
            k = heading_key(norm)
            if k in seen_headings:
                # a table-of-contents page repeats the chapter title; keep the
                # first occurrence only so the outline has one entry per chapter
                continue
            seen_headings.add(k)
            lines.append(f"# {norm}")
            lines.append("")
        else:
            lines.append(format_paragraph(text, lang))
            lines.append("")
    return "\n".join(lines)
