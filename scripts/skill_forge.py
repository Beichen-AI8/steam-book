#!/usr/bin/env python3
"""Scaffold a reusable methodology skill distilled from a book.

Paid-tier "该书方法论 skill 生成" feature. The AI extracts the book's core
methodology; this script turns that into a valid WorkBuddy skill skeleton
(SKILL.md + scripts/ dir) the user can drop into their skills folder and invoke
with one sentence afterwards.

Generated layout:
    <out>/                      (skill folder, name = <slug>)
        SKILL.md
        scripts/                (placeholder for any helper scripts)

The SKILL.md frontmatter uses the provided name/version; the body carries the
methodology the AI supplies, with clearly-marked placeholder sections for the
AI to finish.

Usage:
    python skill_forge.py --name <skill-id> --title <书名> \
        --methodology "<一句话方法论>" --out <dir> [--version 1.0.0]
    python skill_forge.py --template     # print a skeleton SKILL.md
"""

from __future__ import annotations

import argparse
import os
import re
import sys

PLACEHOLDER = "（由 AI 在此填入：基于《{book}》提炼的具体内容）"


def slug(text: str) -> str:
    s = text.strip().lower()
    s = re.sub(r"[^\w\u4e00-\u9fff\- ]+", "", s)
    s = re.sub(r"\s+", "-", s)
    return s or "method-skill"


def render_skill(name: str, title: str, methodology: str, version: str) -> str:
    book = title or "未命名书"
    method = methodology or PLACEHOLDER.format(book=book)
    return (
        "---\n"
        f"name: {name}\n"
        f"version: {version}\n"
        f"description: |\n"
        f"  由《{book}》提炼的方法论 skill：{method}。当用户遇到相关场景、需要该方法论时可一句话调用。\n"
        f"display_name: \"{book}·方法论\"\n"
        "---\n"
        "\n"
        f"# {book}·方法论 skill\n"
        "\n"
        "## 一、来源\n"
        f"- 提炼自：《{book}》\n"
        "- 生成方式：蒸版书的「方法论 skill 生成」能力\n"
        "\n"
        "## 二、核心方法论（一句话）\n"
        f"{method}\n"
        "\n"
        "## 三、何时调用\n"
        f"{PLACEHOLDER.format(book=book)}\n"
        "\n"
        "## 四、使用步骤\n"
        f"{PLACEHOLDER.format(book=book)}\n"
        "\n"
        "## 五、适用边界与注意事项\n"
        f"{PLACEHOLDER.format(book=book)}\n"
        "\n"
        "## 六、示例\n"
        f"{PLACEHOLDER.format(book=book)}\n"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Scaffold a methodology skill from a book.")
    ap.add_argument("--name", help="skill id (lowercase, hyphens), e.g. buffett-margin-of-safety")
    ap.add_argument("--title", help="source book title")
    ap.add_argument("--methodology", help="one-line summary of the core methodology")
    ap.add_argument("--out", help="output skill directory")
    ap.add_argument("--version", default="1.0.0")
    ap.add_argument("--template", action="store_true", help="print a skeleton SKILL.md and exit")
    args = ap.parse_args()

    if args.template:
        print(render_skill("<skill-id>", "<书名>", "<一句话方法论>", "1.0.0"))
        return 0

    if not (args.name and args.out):
        print("ERROR: 需要 --name 和 --out（或 --template）。", file=sys.stderr)
        return 2

    name = slug(args.name)
    os.makedirs(os.path.join(args.out, name, "scripts"), exist_ok=True)
    md = render_skill(name, args.title, args.methodology, args.version)
    with open(os.path.join(args.out, name, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(md)

    print(f"OK 已生成方法论 skill 骨架：{os.path.join(args.out, name)}")
    print("   提醒：SKILL.md 中的占位段落需由 AI 基于原书内容补全后再使用。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
