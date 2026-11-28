#!/usr/bin/env python3
"""Batch-distil many books at once (batch capability).

Dispatches each input to the right extractor based on its type, writes one
Obsidian manuscript per book, and emits a `batch-manifest.json` the AI can use
to drive the optional card / methodology-skill generation.

Routing:
    .epub                     -> extract_epub.py
    .pdf  (has text layer)    -> extract_pdf.py
    .pdf  (scanned, no text)  -> ocr_scan.py
    image (.png/.jpg/...)     -> ocr_scan.py --images

Usage:
    python batch.py --inputs a.epub b.pdf c.png --out <dir> [--lang auto]
    python batch.py --inputs *.pdf --out <dir> --cards-manifest cards.json
    python batch.py --inputs book.pdf --out <dir> --skill-name X --skill-title "书名"
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


def _run(script: str, *cli: str) -> int:
    cmd = [sys.executable, os.path.join(SCRIPT_DIR, script), *cli]
    print(f"\n>>> {' '.join(cmd)}")
    return subprocess.call(cmd)


def classify(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".epub":
        return "epub"
    if ext == ".pdf":
        return "pdf"
    if ext in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"):
        return "image"
    return "unknown"


def main() -> int:
    ap = argparse.ArgumentParser(description="Batch-distil many books into manuscripts.")
    ap.add_argument("--inputs", nargs="+", required=True, help="book files (epub/pdf/images)")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--lang", choices=["zh", "en", "auto"], default="auto")
    ap.add_argument("--cards-manifest", help="if set, run knowledge_cards.py with this manifest")
    ap.add_argument("--skill-name", help="if set, scaffold a methodology skill with this id")
    ap.add_argument("--skill-title", help="source book title for the scaffolded skill")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    results: list[dict] = []
    rc = 0

    for src in args.inputs:
        if not os.path.isfile(src):
            print(f"WARN 跳过不存在的文件: {src}")
            continue
        kind = classify(src)
        base = os.path.splitext(os.path.basename(src))[0]
        out_md = os.path.join(args.out, f"{base}.md")
        if kind == "epub":
            r = _run("extract_epub.py", "--epub", src, "--out", out_md, "--lang", args.lang)
        elif kind == "pdf":
            r = _run("extract_pdf.py", "--pdf", src, "--out", out_md, "--lang", args.lang)
            if r == 3:  # no text layer -> OCR
                print("  (PDF 无文字层，转 OCR)")
                r = _run("ocr_scan.py", "--pdf", src, "--out", out_md, "--lang", args.lang)
        elif kind == "image":
            r = _run("ocr_scan.py", "--images", src, "--out", out_md, "--lang", args.lang)
        else:
            print(f"WARN 不支持的文件类型，跳过: {src}")
            continue
        if r:
            rc = r
        results.append({"source": src, "type": kind, "manuscript": out_md, "exit": r})

    manifest_path = os.path.join(args.out, "batch-manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump({"books": results}, f, ensure_ascii=False, indent=2)
    print(f"\n=== 批量完成，{len(results)} 本，清单 -> {manifest_path} ===")

    if args.cards_manifest:
        r = _run("knowledge_cards.py", "--manifest", args.cards_manifest, "--out",
                 os.path.join(args.out, "cards"))
        if r:
            rc = r
    if args.skill_name:
        r = _run("skill_forge.py", "--name", args.skill_name,
                 "--title", args.skill_title or "", "--out", args.out)
        if r:
            rc = r

    return rc


if __name__ == "__main__":
    raise SystemExit(main())
