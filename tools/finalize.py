#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
finalize — 把 6 个板块的检索产出合并进流水线，一条命令出报告。

替代过去每期手工执行的一串动作：
  归档上一期 raw → 合并 _parts/*.json → 写 highlights → 一致性检查 →
  assemble/all/selftest → 打开浏览器。

用法：
  python3 tools/finalize.py --date 2026-11-23            # 合并 + 出报告
  python3 tools/finalize.py --date 2026-11-23 --open     # 额外打开 HTML
  python3 tools/finalize.py --date 2026-11-23 --dry-run  # 只体检，不写文件
  python3 tools/finalize.py --date 2026-11-23 --links    # 额外跑 check-links

输入：
  data/raw/_parts/{ai_coding,embodied,weekly,anthropic,openai,tibo}.json
  data/raw/_parts/highlights.txt   每行一条主线（5 行左右）

输出：
  data/raw/{ai_coding,embodied,weekly_tibo,companies,highlights}.json
  data/<date>.json + AI新闻速览_<date>.html + index.html + feed.xml
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from newspipe import report_rel  # noqa: E402  （需先把 tools 加进 sys.path）
DATA_DIR = os.path.join(ROOT, "data")
RAW_DIR = os.path.join(DATA_DIR, "raw")
PARTS_DIR = os.path.join(RAW_DIR, "_parts")

PARTS = ["ai_coding", "embodied", "weekly", "anthropic", "openai",
         "gemini", "gemini_quota", "tibo"]
KEYS = ["title", "summary", "sourceName", "sourceUrl", "publishedAt"]  # summaryFull 可缺，自动补
MAX_TITLE, MIN_SUM, MAX_SUM = 70, 60, 320
RAW_FILES = ["ai_coding.json", "embodied.json", "weekly_tibo.json",
             "companies.json", "gemini.json", "gemini_quota.json",
             "highlights.json"]

C_RED, C_YEL, C_GRN, C_DIM, C_OFF = "\033[31m", "\033[33m", "\033[32m", "\033[2m", "\033[0m"
if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
    C_RED = C_YEL = C_GRN = C_DIM = C_OFF = ""


def die(msg: str) -> None:
    print(f"{C_RED}✗ {msg}{C_OFF}")
    sys.exit(2)


def load_parts() -> dict[str, list]:
    if not os.path.isdir(PARTS_DIR):
        die(f"缺少 {PARTS_DIR}；先让 6 个板块分别写入")
    out, missing = {}, []
    for name in PARTS:
        p = os.path.join(PARTS_DIR, f"{name}.json")
        if not os.path.exists(p):
            missing.append(name)
            continue
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            die(f"{name}.json 不是合法 JSON：{e}")
        # 容忍 {"anthropic": [...]} 这种带壳写法（子 agent 偶尔会多包一层）
        if isinstance(data, dict):
            if isinstance(data.get(name), list):
                data = data[name]
            else:
                lists = [v for v in data.values() if isinstance(v, list)]
                if len(lists) == 1:
                    data = lists[0]
        if not isinstance(data, list) or not data:
            die(f"{name}.json 必须是非空数组")
        out[name] = data
    if missing:
        die(f"缺少板块文件：{', '.join(missing)}")
    return out


def load_highlights() -> list[str]:
    p = os.path.join(PARTS_DIR, "highlights.txt")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            hl = [ln.strip() for ln in f if ln.strip()]
        if not hl:
            die("highlights.txt 为空")
        return hl[:6]
    p = os.path.join(PARTS_DIR, "highlights.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)[:6]
    die("缺少 _parts/highlights.txt（每行一条主线）")


def is_homepage(url: str) -> bool:
    rest = url.split("://", 1)[-1]
    return "/" not in rest or rest.rstrip("/") == rest.split("/", 1)[0]


def check(parts: dict[str, list]) -> list[str]:
    """返回错误列表；顺带把 summaryFull / publishedAt 缺失补上（原地改）。"""
    errors, seen = [], {}
    for name, items in parts.items():
        for i, it in enumerate(items, 1):
            tag = f"{name}#{i}"
            for k in KEYS:
                if k not in it or it[k] in ("", None):
                    errors.append(f"{tag} 缺字段 {k}")
            if errors and errors[-1].startswith(tag):
                continue
            if len(it["title"]) > MAX_TITLE:
                errors.append(f"{tag} 标题 {len(it['title'])} 字 > {MAX_TITLE}")
            it["summaryFull"] = it["summary"]  # 统一以 summary 为准，避免两份不一致
            if it["summaryFull"] != it["summary"]:
                it["summaryFull"] = it["summary"]
            n = len(it["summary"])
            if not (MIN_SUM <= n <= MAX_SUM):
                errors.append(f"{tag} 摘要 {n} 字，需 {MIN_SUM}~{MAX_SUM}")
            if "【值得关注" not in it["summary"]:
                errors.append(f"{tag} 摘要缺【值得关注】")
            if is_homepage(it["sourceUrl"]):
                errors.append(f"{tag} sourceUrl 是首页：{it['sourceUrl']}")
            url = it["sourceUrl"]
            if url in seen:
                errors.append(f"{tag} 与 {seen[url]} 同链接：{url}")
            else:
                seen[url] = tag
    return errors


def archive_prev(date: str) -> str | None:
    """把当前 data/raw 的 5 个文件归档到上期目录。"""
    prev = None
    for p in glob.glob(os.path.join(DATA_DIR, "*.json")):
        name = os.path.basename(p)[:-5]
        try:
            dt.datetime.strptime(name, "%Y-%m-%d")
        except ValueError:
            continue
        if name < date and (prev is None or name > prev):
            prev = name
    if not prev:
        return None
    src = [os.path.join(RAW_DIR, f) for f in RAW_FILES]
    if not all(os.path.exists(p) for p in src):
        return None
    dest = os.path.join(RAW_DIR, prev)
    os.makedirs(dest, exist_ok=True)
    for p in src:
        shutil.copy2(p, os.path.join(dest, os.path.basename(p)))
    return prev


def write_raw(parts: dict[str, list], highlights: list[str]) -> None:
    def dump(name, obj):
        with open(os.path.join(RAW_DIR, name), "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)

    dump("ai_coding.json", parts["ai_coding"])
    dump("embodied.json", parts["embodied"])
    dump("weekly_tibo.json", {"weekly": parts["weekly"], "tibo": parts["tibo"]})
    dump("companies.json", {"anthropic": parts["anthropic"], "openai": parts["openai"]})
    dump("gemini.json", parts["gemini"])
    dump("gemini_quota.json", parts["gemini_quota"])
    dump("highlights.json", highlights)


def run(cmd: list[str]) -> int:
    print(f"{C_DIM}$ {' '.join(cmd)}{C_OFF}")
    return subprocess.call(cmd, cwd=ROOT)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--open", action="store_true", help="渲染后打开 HTML")
    ap.add_argument("--links", action="store_true", help="额外跑 check-links")
    ap.add_argument("--dry-run", action="store_true", help="只体检，不写文件")
    args = ap.parse_args()

    dt.datetime.strptime(args.date, "%Y-%m-%d")
    data_file = os.path.join(DATA_DIR, f"{args.date}.json")
    has_parts = os.path.isdir(PARTS_DIR) and any(
        f.endswith(".json") for f in os.listdir(PARTS_DIR))

    # 幂等：已经合并过（没有 _parts）但当日数据已存在时，直接跑流水线，
    # 这样 publish.sh 可以无条件调用本脚本而不会误删已审校的数据文件。
    if not has_parts:
        if not os.path.exists(data_file):
            die(f"既没有 {PARTS_DIR}，也没有 {data_file}；先让各板块写入 _parts")
        print(f"▶ {args.date}  已合并过，跳过合并，直接跑流水线")
        if run(["bash", "tools/daily.sh", args.date]) != 0:
            die("流水线失败（见上方输出）")
        if args.links:
            run(["python3", "tools/newspipe.py", "check-links", "--date", args.date])
        html = os.path.join(ROOT, report_rel(args.date))
        if args.open and os.path.exists(html):
            subprocess.call(["open", html])
            print(f"✓ 已在浏览器打开：{html}")
        return 0

    parts = load_parts()
    highlights = load_highlights()

    errors = check(parts)
    counts = " · ".join(f"{k} {len(v)}" for k, v in parts.items())
    total = sum(len(v) for v in parts.values())
    print(f"▶ {args.date}  共 {total} 条（{counts}）")
    print(f"  主线 {len(highlights)} 条")

    if errors:
        print(f"{C_RED}✗ {len(errors)} 个问题：{C_OFF}")
        for e in errors[:20]:
            print(f"  - {e}")
        return 2
    print(f"{C_GRN}✓ 板块体检通过{C_OFF}")

    if args.dry_run:
        print(f"{C_YEL}（dry-run，未写入）{C_OFF}")
        return 0

    prev = archive_prev(args.date)
    if prev:
        print(f"✓ 上期 raw 已归档到 data/raw/{prev}/")
    write_raw(parts, highlights)
    shutil.rmtree(PARTS_DIR, ignore_errors=True)
    print("✓ 已合并 data/raw，_parts 已清理")

    # daily.sh 负责 拼装 -> 校验+渲染+索引 -> 产物自检，失败即非零退出
    if run(["bash", "tools/daily.sh", args.date]) != 0:
        die("流水线失败（见上方输出）")

    html = os.path.join(ROOT, report_rel(args.date))
    if not os.path.exists(html):
        die(f"未生成 {html}")

    if args.links:
        run(["python3", "tools/newspipe.py", "check-links", "--date", args.date])

    if args.open and os.path.exists(html):
        subprocess.call(["open", html])
        print(f"✓ 已在浏览器打开：{html}")

    print(f"\n{C_GRN}✓ 完成：{html}{C_OFF}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
