#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
brief — 为单个板块生成「检索简报」，替代人工抄写长提示词。

为什么存在：
  早期每期都要在主 agent 的提示词里手抄一遍「时间窗口 + 去重清单 +
  字段规则」，6 个板块就是 6 份长提示词，单次生成固定消耗几千 token，
  而且清单容易抄漏。现在把这些放进代码，子 agent 自己读：

    python3 tools/brief.py --date 2026-11-23 --section ai_coding

  去重不再靠提示词：跨期同链接、跨板块同链接由 finalize.py + newspipe
  的 validate 强制判错，简报里只给「同板块上期已用标题」提示选题。

用法：
  python3 tools/brief.py --date 2026-11-23 --section ai_coding
  python3 tools/brief.py --date 2026-11-23 --section ai_coding --prompt
  python3 tools/brief.py --date 2026-11-23            # 列出全部板块
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")

# slug -> (板块名, 是否焦点, 输出文件名, 建议条数)
SECTIONS = {
    "ai_coding": ("AI Coding", True, "ai_coding.json", 4),
    "embodied": ("具身智能", True, "embodied.json", 4),
    "weekly": ("一周大事", False, "weekly.json", 5),
    "anthropic": ("Anthropic（A社）", False, "anthropic.json", 4),
    "openai": ("OpenAI", False, "openai.json", 4),
    "gemini": ("Gemini（谷歌）", False, "gemini.json", 4),
    "gemini_quota": ("Gemini · 额度与重置信号", False, "gemini_quota.json", 4),
    "tibo": ("Tibo · Codex 额度重置信号", False, "tibo.json", 5),
}
FOCUS_DAYS, GENERAL_DAYS, LOOKBACK = 3, 7, 7

# 每个板块的选题分工提示（一两句，避免跨板块撞题）
FOCUS_HINT = {
    "ai_coding": "编码 agent 的能力/定价、工具链与 CLI 变更、开源模型与许可、基准实测、企业采购与集成。",
    "embodied": "本体量产与交付、融资与估值、模型与数据、真实场景落地、政策与标准。",
    "weekly": "芯片/算力/电力、监管与政策、巨额融资与并购、资本市场、AI 安全事件、大厂战略。",
    "anthropic": "Anthropic/Claude 的公司层面：IPO、模型发布、企业合作、监管、算力协议。",
    "openai": "OpenAI 的公司层面：模型与产品、诉讼与监管、融资、算力协议、组织人事。",
    "gemini": "Gemini 模型能力与产品：新版本发布、基准成绩、编码/多模态能力、与 Cursor/Codex 等工具集成、企业落地。",
    "gemini_quota": "Gemini 的额度/限流/重置信号：AI Studio、Gemini CLI、Code Assist、Google One AI 的配额变更、限流公告、重置与补偿、社区实测。",
    "tibo": "Codex 额度/重置/并池的官方口径与社区实测；Tibo 本人动态。",
}

# 归属边界：同一事件只能由一个板块写。跨板块同事件（来源不同时链接查重拦不住）
# 是过去最常见的返工原因，这里写成硬约束，让检索方一开始就避开。
EXCLUDE = {
    "ai_coding": "模型/公司的发布本身（归 OpenAI、Anthropic 板块）；只写对开发者的工具链影响。",
    "embodied": "宏观政策与资本市场（归「一周大事」）；机器人公司的财报宏观口径也归后者。",
    "weekly": "以 Anthropic/Claude 或 OpenAI/ChatGPT 为唯一主体的公司新闻（含挂牌、股价、模型），归各自板块。",
    "anthropic": "Claude Code / Claude 的版本发布（归 AI Coding）；OpenAI 的任何动态。",
    "openai": "Codex 的额度与并池细则（归 Tibo 板块）；Anthropic 的任何动态。",
    "gemini": "Gemini 的额度/限流/重置（归「Gemini · 额度与重置信号」）；Anthropic/OpenAI 的任何动态。",
    "gemini_quota": "Gemini 的模型能力与版本发布（归「Gemini（谷歌）」）；非 Gemini 的配额话题。",
    "tibo": "OpenAI 的模型发布与融资（归 OpenAI）；非 Codex 的产品线。",
}


def parse_date(s: str) -> dt.date:
    return dt.datetime.strptime(s, "%Y-%m-%d").date()


def report_dates() -> list[str]:
    out = []
    for p in glob.glob(os.path.join(DATA_DIR, "*.json")):
        name = os.path.basename(p)[:-5]
        try:
            parse_date(name)
        except ValueError:
            continue
        out.append(name)
    return sorted(out)


def recent(dates: list[str], date: str, days: int = LOOKBACK) -> list[str]:
    d = parse_date(date)
    return [x for x in dates if 0 < (d - parse_date(x)).days <= days]


def load(date: str) -> dict:
    with open(os.path.join(DATA_DIR, f"{date}.json"), encoding="utf-8") as f:
        return json.load(f)


def section_titles(date: str, label: str) -> list[str]:
    try:
        data = load(date)
    except (OSError, json.JSONDecodeError):
        return []
    for s in data.get("sections", []):
        if s.get("label") == label:
            return [i.get("title", "") for i in s.get("items", [])]
    return []


def build(date: str, slug: str) -> str:
    label, focus, out_name, want = SECTIONS[slug]
    d = parse_date(date)
    weekday = "一二三四五六日"[d.weekday()]
    span = FOCUS_DAYS if focus else GENERAL_DAYS
    dates = report_dates()
    hist = recent(dates, date)
    prev = [x for x in dates if x < date]
    start = d - dt.timedelta(days=span)
    # 与 newspipe 校验保持一致：不得早于上一期（跳期则不得早于上一期次日）
    if prev:
        gap0 = (d - parse_date(prev[-1])).days
        floor0 = parse_date(prev[-1]) + (dt.timedelta(days=1) if gap0 >= 2 else dt.timedelta(0))
        if floor0 > start:
            start = floor0

    lines = []
    lines.append(f"# 简报 · {date}（周{weekday}）· {label}")
    lines.append(f"窗口：{start} ~ {date}（北京时间，≤{span} 天{'，焦点板块' if focus else ''}）")
    lines.append(f"条数：{want} 条（±1 可接受）")
    lines.append(f"唯一输出：data/raw/_parts/{out_name}")
    if prev:
        gap = (d - parse_date(prev[-1])).days
        floor = (parse_date(prev[-1]) + (dt.timedelta(days=1) if gap >= 2 else dt.timedelta(0))).isoformat()
        lines.append(f"上一期：{prev[-1]}（间隔 {gap} 天）。")
        lines.append(f"**硬约束：不得报 {floor} 之前的新闻**（早于该日会被校验判错、无法出刊）。")
        allowed = []
        cur = parse_date(floor)
        while cur <= d:
            allowed.append(cur.isoformat())
            cur += dt.timedelta(days=1)
        lines.append(f"**可用发布日期白名单：{' / '.join(allowed)}**（只有这些日期能进本期）")
    lines.append("")

    lines.append("## 字段")
    lines.append('{"title","summary","summaryFull","sourceName","sourceUrl","publishedAt"}')
    lines.append("- title ≤ 70 字，关键数字/版本号进标题；无营销腔")
    lines.append("- summary 60~320 字，含且仅含一句以「【值得关注】」开头的解读；summaryFull 同 summary")
    lines.append("- sourceName 用媒体名；sourceUrl 必须是具体文章页（非首页），HTTP 200")
    lines.append("- publishedAt = ISO8601 UTC 带毫秒（北京时间 − 8h）")
    lines.append("")

    lines.append("## 去重")
    if hist:
        lines.append(f"近 {LOOKBACK} 天已发布：{', '.join(hist)}。跨期同链接会被工具链判错。")
    else:
        lines.append("近 7 天无其它期。")
    same = []
    for h in hist:
        for t in section_titles(h, label):
            same.append((h, t))
    if same:
        lines.append(f"本板块近期已用（避免同题，除非有新事实并换链接）：")
        for h, t in same[-10:]:
            lines.append(f"  - [{h[5:]}] {t}")
    lines.append("")

    lines.append("## 避免重复（重要）")
    lines.append("- 「状态未变」不单独成条：如「今天仍无重置」「额度仍为 0%」，除非有新的数字、新决定或官方新口径。")
    lines.append("- 同一事件的新进展可以写，但标题必须体现「新事实」（新时间点、新数字、新主体）。")
    lines.append("")

    lines.append("## 成本约束（重要）")
    lines.append("- 先 1 次 web_search（多关键词并行）圈定候选，不要逐条搜。")
    lines.append("- 每条只对 1 个最关键来源跑 readurl 核对数字/时间/版本号；够用就停，不做三方交叉。")
    lines.append("- 目标：≤4 次 web_search、≤7 次 readurl、≤8 分钟。")
    lines.append("- 拿不到原文就换一条候选，禁止编造。")
    lines.append("")

    lines.append("## 选题")
    lines.append(FOCUS_HINT[slug])
    lines.append(f"边界（不写）：{EXCLUDE[slug]}")
    lines.append("")

    lines.append("## 完成后")
    lines.append(f"只写 data/raw/_parts/{out_name}。")
    lines.append(f"**写完后必须自检**：`python3 tools/brief.py --date {date} --section {slug} --check`，"
                 "必须显示「✓ 自检通过」才算完成（它会查日期白名单、字数、必填字段）。")
    lines.append(f"自检通过后回一行：「{label} 已写入 N 条」。")
    lines.append("不要改 data/raw/ 下其它文件，不要跑 git，不要写 highlights。")
    return "\n".join(lines)


PROMPT = """你是「每日 AI 新闻速览」的检索研究员，工作目录 {root}。
报告日期 {date}，你负责 **{label}** 板块。

先执行：`python3 tools/brief.py --date {date} --section {slug}`
严格按简报执行（窗口、字段、去重、成本约束都在里面），产出写入
`data/raw/_parts/{out}`，最后只回一行「{label} 已写入 N 条」。
"""

PROMPT_MULTI = """你是「每日 AI 新闻速览」的检索研究员，工作目录 {root}。
报告日期 {date}，你负责 {n} 个板块：{labels}。

对每个板块依次执行：
{cmds}

每个板块都要严格按自己的简报执行（窗口、字段、去重、边界、成本约束），
产出分别写入：{outs}
最后只回一行：{labels_short} 各写入 N 条。
"""


def plan() -> str:
    return "\n".join([
        "编队建议：",
        "",
        "6 路（默认，最快，单 agent 只做一块）：",
        "  ai_coding | embodied | weekly | anthropic | openai | tibo",
        "",
        "4 路（省 2 份固定开销，但一般板块 agent 要写 8~9 条，wall clock 约 +40%）：",
        "  ai_coding | embodied | weekly+tibo | anthropic+openai",
        "",
        "用法：--section ai_coding 或 --section weekly,tibo",
    ])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--section", help="板块 slug，多个用逗号分隔")
    ap.add_argument("--prompt", action="store_true", help="输出可直接下发的提示词")
    ap.add_argument("--plan", action="store_true", help="输出编队建议")
    ap.add_argument("--check", action="store_true", help="自检 _parts 里本板块产出（日期白名单/字数/字段）")
    args = ap.parse_args()

    parse_date(args.date)  # 校验格式

    if args.plan:
        print(plan())
        return 0

    if args.check:
        return check_parts(args.date, args.section)

    if not args.section:
        print(f"{args.date} 板块：")
        for slug, (label, focus, out, want) in SECTIONS.items():
            print(f"  {slug:<10} {label:<24} {'焦点' if focus else '一般'}  {want} 条 -> {out}")
        return 0

    slugs = [s.strip() for s in args.section.split(",") if s.strip()]
    unknown = [s for s in slugs if s not in SECTIONS]
    if unknown:
        print(f"未知板块：{', '.join(unknown)}；可选：{', '.join(SECTIONS)}")
        return 2

    if args.prompt:
        if len(slugs) == 1:
            s = slugs[0]
            print(PROMPT.format(root=ROOT, date=args.date, label=SECTIONS[s][0],
                                slug=s, out=SECTIONS[s][2]))
        else:
            cmds = "\n".join(f"  - `python3 tools/brief.py --date {args.date} --section {s}`"
                             for s in slugs)
            print(PROMPT_MULTI.format(
                root=ROOT, date=args.date, n=len(slugs),
                labels="、".join(SECTIONS[s][0] for s in slugs),
                labels_short=" / ".join(SECTIONS[s][0] for s in slugs),
                cmds=cmds,
                outs="、".join(f"data/raw/_parts/{SECTIONS[s][2]}" for s in slugs)))
    else:
        for s in slugs:
            print(build(args.date, s))
            if len(slugs) > 1:
                print("\n" + "=" * 40 + "\n")
    return 0




def check_parts(date: str, section: str | None) -> int:
    """写完自检：日期是否在白名单、标题/摘要长度、必填字段。"""
    import json
    slugs = [s.strip() for s in section.split(",")] if section else list(SECTIONS)
    d = parse_date(date)
    dates = report_dates()
    prev = [x for x in dates if x < date]
    floor = parse_date(prev[-1]) if prev else d
    if prev:
        gap = (d - parse_date(prev[-1])).days
        if gap >= 2:
            floor += dt.timedelta(days=1)
    allowed = {floor.isoformat()}
    cur = floor
    while cur < d:
        cur += dt.timedelta(days=1)
        allowed.add(cur.isoformat())
    bad = 0
    for slug in slugs:
        p = os.path.join(ROOT, "data", "raw", "_parts", SECTIONS[slug][2])
        if not os.path.exists(p):
            print(f"✗ 缺 {p}")
            bad += 1
            continue
        items = json.load(open(p, encoding="utf-8"))
        for i, it in enumerate(items, 1):
            errs = []
            day = (it.get("publishedAt") or "")[:10]
            if day not in allowed:
                errs.append(f"日期 {day} 不在白名单 {sorted(allowed)}")
            if len(it.get("title", "")) > 70:
                errs.append("标题超 70 字")
            n = len(it.get("summary", ""))
            if not (60 <= n <= 320):
                errs.append(f"摘要 {n} 字，需 60~320")
            if "【值得关注" not in it.get("summary", ""):
                errs.append("缺【值得关注】")
            if errs:
                bad += 1
                print(f"✗ {slug}#{i} {it.get('title','')[:30]}…：" + "；".join(errs))
        print(f"{'✓' if not bad else '·'} {slug}: {len(items)} 条")
    print("✓ 自检通过" if not bad else f"✗ {bad} 处需修")
    return 0 if not bad else 1

if __name__ == "__main__":
    sys.exit(main())
