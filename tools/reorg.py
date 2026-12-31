#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
reorg — 把根目录的历史报告归位到 archive/YYYY-MM-Wn/（幂等，可重复跑）。

  AI新闻速览_2026-09-14.html  ->  archive/2026-09-W2/AI新闻速览_2026-09-14.html

周的定义：每月 1–7 日为 W1，8–14 日为 W2，15–21 为 W3，22–28 为 W4，29 日起为 W5。

用法：
  python3 tools/reorg.py --dry-run   # 只看会移动哪些
  python3 tools/reorg.py             # 实际移动并重建 index/feed
"""
from __future__ import annotations

import argparse
import glob
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from newspipe import report_path, week_name  # noqa: E402

PREFIX = "AI新闻速览_"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    srcs = sorted(glob.glob(os.path.join(ROOT, f"{PREFIX}*.html")))
    if not srcs:
        print("根目录没有待归位的报告")
        return 0

    moved, skipped = 0, 0
    for src in srcs:
        fn = os.path.basename(src)
        date = fn[len(PREFIX):-len(".html")]
        try:
            week = week_name(date)
        except ValueError:
            print(f"  跳过（文件名日期不合法）：{fn}")
            skipped += 1
            continue
        dst = report_path(date)
        rel = os.path.relpath(dst, ROOT)
        if args.dry_run:
            print(f"  {fn}  ->  {rel}")
            moved += 1
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.exists(dst):
            os.remove(src)          # 目标已存在，删掉根目录的重复件
            print(f"  = 已存在，删除重复件：{rel}")
        else:
            shutil.move(src, dst)
            print(f"  ✓ {fn}  ->  {rel}")
        moved += 1

    print(f"\n{'计划' if args.dry_run else '完成'}：{moved} 份归位，{skipped} 份跳过")
    if args.dry_run or not moved:
        return 0

    print("\n▶ 重建索引")
    return subprocess.call(["python3", "tools/newspipe.py", "index"], cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main())
