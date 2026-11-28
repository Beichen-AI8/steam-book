#!/usr/bin/env python3
"""Render knowledge cards from a manifest into Obsidian-ready Markdown.

This is the mechanical half of the "知识卡片抽取" feature. The AI does the
*intellectual* work (deciding which concepts/methods in the book deserve a card
and writing the content); this script enforces the 7-section v2.0 card format
used across the user's Vault and emits one .md per card plus an index.

Card format (matches the 7-section v2.0 card standard used across the user's
knowledge base — "书蒸馏卡 / 外源卡 / 公共概念卡"):
    ① 知识概念｜定义      ② 能解决什么问题（适用场景）
    ③ 核心做法 / 原理     ④ 局限 & 边界
    ⑤ 例子 / 案例         ⑥ 来源 / 关联卡片（[[双链]]）
    ⑦ 个人思考 / 验证记录（占位，留空则自动补 🧪 待结合实操验证补充…）

Manifest (.json):
{
  "cards": [
    {
      "title": "卡片名",
      "type": "外源卡 | 内源卡 | 方法论卡",
      "sections": {
        "concept": "...", "problem": "...", "method": "...",
        "boundary": "...", "example": "...", "source": "[[双链]]",
        "reflection": "..."    // optional; falls back to the 🧪 placeholder
      }
    }
  ]
}

Usage:
    python knowledge_cards.py --manifest cards.json --out <cards_dir>
    python knowledge_cards.py --template            # print a blank card template
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

REFLECTION_PLACEHOLDER = "🧪 待结合实操验证补充…"

SECTION_ORDER = [
    ("concept", "① 知识概念｜定义"),
    ("problem", "② 能解决什么问题（适用场景）"),
    ("method", "③ 核心做法 / 原理"),
    ("boundary", "④ 局限 & 边界"),
    ("example", "⑤ 例子 / 案例"),
    ("source", "⑥ 来源 / 关联卡片"),
    ("reflection", "⑦ 个人思考 / 验证记录"),
]


def slug(text: str) -> str:
    s = text.strip().lower()
    s = re.sub(r"[^\w\u4e00-\u9fff\- ]+", "", s)
    s = re.sub(r"\s+", "-", s)
    return s or "card"


def render_card(card: dict) -> str:
    title = card.get("title") or "未命名卡片"
    ctype = card.get("type") or "外源卡"
    secs = card.get("sections") or {}
    lines = [
        "---",
        f"卡片名: {title}",
        f"类型: {ctype}",
        "---",
        "",
        f"# {title}",
        "",
    ]
    for key, heading in SECTION_ORDER:
        val = (secs.get(key) or "").strip()
        if key == "reflection" and not val:
            val = REFLECTION_PLACEHOLDER
        lines.append(f"## {heading}")
        lines.append("")
        lines.append(val)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_index(cards: list[dict]) -> str:
    lines = ["# 知识卡片索引", ""]
    for c in cards:
        t = c.get("title") or "未命名卡片"
        lines.append(f"- [[{slug(t)}|{t}]]")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Render knowledge cards from a manifest.")
    ap.add_argument("--manifest", help="path to cards .json")
    ap.add_argument("--out", help="output directory for card .md files")
    ap.add_argument("--template", action="store_true", help="print a blank card template and exit")
    args = ap.parse_args()

    if args.template:
        print(json.dumps({
            "cards": [{
                "title": "示例卡片名",
                "type": "外源卡",
                "sections": {
                    "concept": "（≥60 中文字：定义这个知识是什么）",
                    "problem": "（≥60 中文字：它解决什么场景的问题）",
                    "method": "（≥60 中文字：核心做法/原理）",
                    "boundary": "（≥60 中文字：局限与边界）",
                    "example": "（真实案例，禁止编造）",
                    "source": "[[关联卡片名]]",
                    "reflection": "（可选，验证后填；留空则自动补占位）",
                },
            }]
        }, ensure_ascii=False, indent=2))
        return 0

    if not args.manifest or not args.out:
        print("ERROR: 需要 --manifest 和 --out（或 --template）。", file=sys.stderr)
        return 2
    if not os.path.isfile(args.manifest):
        print(f"ERROR: manifest 不存在: {args.manifest}", file=sys.stderr)
        return 2

    with open(args.manifest, encoding="utf-8") as f:
        data = json.load(f)
    cards = data.get("cards") or []
    if not cards:
        print("ERROR: manifest 中没有 cards。", file=sys.stderr)
        return 2

    os.makedirs(args.out, exist_ok=True)
    for c in cards:
        title = c.get("title") or "未命名卡片"
        md = render_card(c)
        path = os.path.join(args.out, f"{slug(title)}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(md)
    index = render_index(cards)
    with open(os.path.join(args.out, "index.md"), "w", encoding="utf-8") as f:
        f.write(index)

    print(f"OK 生成 {len(cards)} 张卡片 + 索引 -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
