# 每日 AI 新闻速览 · newspipe

把「每日 AI 晨报」从**每天手写一个 HTML**，改成**内容（JSON）+ 渲染（模板）+ 校验（审计）**的工具链。

## 为什么改

原工作流（`~/Desktop/丶/documentation/workBuddy/尝鲜/`）里没有真正的生成脚本——每天由 LLM 直接手写
一个内嵌 `DATA` 的 HTML，只有 `gen_publish.py` 负责复制文件做部署。这带来几类反复踩到的坑：

| 老问题 | 表现 | 现在怎么解 |
|---|---|---|
| 无内容/渲染分离 | 每天重写 30KB HTML，样式与逻辑容易漂移 | 内容进 `data/*.json`，HTML 由 `tools/template.html` 渲染 |
| 新鲜度失控 | 焦点板块混入 5–10 天前旧闻，用户多次复检打回 | `validate` 强制审计：**焦点板块 ≤3 天 / 其余 ≤7 天**，越界即报错并**阻断渲染** |
| 序号 / 总数对不上 | 手工挪条目后断号、`total` 与实际条数不一致 | 渲染时全局重排序号、总数自动统计 |
| 相对日期渲染错 | `fmtTime` 把所有过去日期都标成「昨天」 | 重写为 `今天/昨天/前天/N天前`，并有 `selftest.js` 断言 |
| 索引按 mtime 排序 | 重跑一份旧报告，它跳到列表最前 | 按**文件名日期**降序；`index.html` + `feed.xml` 自动生成 |
| 路径写死 | `gen_publish.py` 里硬编码绝对路径 | 全部相对仓库根目录，零依赖（仅标准库） |

## 目录结构

```
news/
├── tools/
│   ├── newspipe.py     # 主工具：new / assemble / validate / render / index / check-links / all / path
│   ├── template.html   # 单文件报告模板（占位符 __DATA__ / __TITLE__ / __DESC__ / __BUILD__）
│   ├── selftest.js     # 渲染产物自检：桩 DOM 执行 JS + 结构 + 新鲜度断言
│   ├── readurl.py      # curl 抓网页抽正文（核实来源；沙箱里 web_fetch 常被 DNS 拦）
│   ├── brief.py        # 单板块检索简报（窗口/字段/去重/边界/成本约束）
│   ├── finalize.py     # 体检 → 归档 → 合并 _parts → 出报告（幂等）
│   ├── reorg.py        # 把根目录旧报告归位到 archive/（幂等）
│   ├── shot.sh         # 可选：headless 截图做排版 QA
│   ├── daily.sh        # 拼装 → 校验渲染 → 自检
│   └── publish.sh      # finalize → 提交 → 推送（GitHub 归档）
├── archive/            # 报告产物，按「年-月-周」归档
│   ├── 2026-11-W4/AI新闻速览_2026-11-23.html
│   └── …               # 每月 1–7 日 W1、8–14 日 W2、15–21 日 W3、22–28 日 W4、29 日起 W5
├── data/
│   ├── YYYY-MM-DD.json # 每日内容（唯一需要人/LLM 写的文件）
│   └── raw/            # 检索原始产出（assemble 的输入）+ 按期留档 raw/<date>/
├── _scratch/           # 回归用样例，不参与渲染
├── index.html          # 归档索引（按周分组，链接指向 archive/）
└── feed.xml            # RSS 2.0
```

产物路径统一由 `newspipe.py path --date YYYY-MM-DD` 计算，脚本里不要硬编码报告路径：

```bash
python3 tools/newspipe.py path --date 2026-11-23
# archive/2026-11-W4/AI新闻速览_2026-11-23.html
python3 tools/reorg.py --dry-run   # 查看待归位的旧报告
```

## 用法

完整流程（推荐）：

```bash
tools/daily.sh 2026-09-14     # 拼装 -> 校验+渲染+索引 -> 产物自检
tools/publish.sh 2026-09-14   # 生成 + 提交 + 推送到 GitHub（归档）
```

`publish.sh` 会先跑 `daily.sh`（**校验不过直接中止，不会提交半成品**），再按 Dreame 固定格式生成提交描述并推送；
推送被拒时自动 `git pull --rebase` 重推，遇冲突则停下报告，不做 force push。

分步：

```bash
# 1) 检索产出放进 data/raw/（见下方「raw 约定」），然后拼装成当日数据文件
python3 tools/newspipe.py assemble --date 2026-09-14 --highlights "主线一|主线二|主线三"

# 2) 只校验，不写文件（查看新鲜度审计表）
python3 tools/newspipe.py validate --date 2026-09-14

# 3) 校验 + 渲染 + 重建索引
python3 tools/newspipe.py all --date 2026-09-14

# 从空白骨架开始（不用 raw，手写 data/*.json 时用）
python3 tools/newspipe.py new --date 2026-09-15

# 其它
python3 tools/newspipe.py render --date 2026-09-14 --force   # 校验失败也渲染
python3 tools/newspipe.py check-links --date 2026-09-14      # 探测来源链接可达性
node tools/selftest.js AI新闻速览_2026-09-14.html            # 产物自检
python3 tools/readurl.py "<url>" --grep "关键词"             # 核实来源
```

退出码：`0` 通过、`1` 校验有错误、`2` 数据缺陷或渲染被拒——方便挂到 CI / 定时任务上。

### 低成本流程（推荐，2026-11 起）

把「查重 / 校验 / 合并 / 渲染」全部下沉到脚本，提示词里只留板块名：

```bash
# 1) 每个板块一个检索 agent，提示词两行：
#    先跑 python3 tools/brief.py --date <date> --section <slug>
#    产出写 data/raw/_parts/<slug>.json
python3 tools/brief.py --date 2026-11-26 --section ai_coding          # 先看简报
python3 tools/brief.py --date 2026-11-26 --prompt --section ai_coding # 直接产出提示词

# 2) 主线 5 行写进 data/raw/_parts/highlights.txt

# 3) 一条命令：体检 → 归档上期 raw → 合并 → 校验 → 渲染 → 索引 → 自检
python3 tools/finalize.py --date 2026-11-26
python3 tools/finalize.py --date 2026-11-26 --open      # 顺带打开浏览器
python3 tools/finalize.py --date 2026-11-26 --links     # 顺带并发探活
python3 tools/finalize.py --date 2026-11-26 --dry-run   # 只体检，不写任何文件
```

`brief.py` 现场生成：时间窗口（焦点 3 天 / 一般 7 天）、空档天数、字段与长度规则、
**近 7 天同板块已用标题**、**板块边界（不写什么）**、成本约束（≤4 次 search、≤7 次 readurl）。
`finalize.py` 在合并前拦截：标题超长、摘要字数越界、缺【值得关注】、首页链接、跨板块同链接；
跨期同链接与标题相似度由 `newspipe.py validate` 兜底。

成本模型（对比 2026-11 之前的手工做法）：

| 环节 | 旧 | 新 |
|---|---|---|
| 6 份板块提示词 | 每份约 1.1k token，去重清单靠手抄 | 每份约 60 token，简报由脚本现场生成 |
| 来源核对 | 每条 2–3 个来源交叉验证 | 每条 1 个关键来源 + 工具链查重/查新 |
| 合并 raw、写 highlights、归档 | 手写约 40 行 Python | 一条 `finalize.py` |
| 排版 QA | 每期 headless 截图再读图 | 默认跳过，改版时 `tools/shot.sh` 截一次 |
| 对话交付 | 全文 25+ 条贴进对话（约 9k token） | 主线 + 标题清单（约 1.5k token） |

编队选择（`brief.py --plan`）：

- **6 路（默认）**：`ai_coding | embodied | weekly | anthropic | openai | tibo`，wall clock 最短。
- **4 路**：`ai_coding | embodied | weekly+tibo | anthropic+openai`，省两份固定开销，
  但一般板块要写 8–9 条，wall clock 约 +40%，适合不赶时间的补刊。

经验值：单期 token 约降一半，wall clock 从 13–15 分钟降到 7 分钟（6 路）；
`check-links` 并发化后从 ~40 秒降到 ~4 秒，全量覆盖不抽样。

### raw 约定（`data/raw/`）

`assemble` 按固定文件名拼装，缺失的板块会报错（`--allow-missing` 可放行）：

| 文件 | 键 | 去向板块 |
|---|---|---|
| `ai_coding.json` | 数组（4 条） | AI Coding（焦点） |
| `embodied.json` | 数组（4 条） | 具身智能（焦点） |
| `weekly_tibo.json` | `{"weekly": […5], "tibo": […5]}` | 一周大事 / Tibo |
| `companies.json` | `{"anthropic": […4], "openai": […4]}` | Anthropic（A社）/ OpenAI |
| `highlights.json` | 数组（可选） | 「📌 本期主线」卡片 |

### ⚠️ 拼装会覆盖当日数据文件

`assemble` 无条件以 `data/raw/` 为准重写 `data/<date>.json`。而人工审校（跨板块去重、改标题、
换来源）通常直接改 `data/<date>.json`。因此：

- **`daily.sh` 默认不再重拼已存在的 `data/<date>.json`**，需要重建时显式给 `REASSEMBLE=1`
- 审校期间改的是 `data/raw/*.json` 时，注意**检索方可能在你改完之后再次写入同一个文件**——
  2026-09-29 期真的踩过一次：研究员在我改好标题之后重写了 `companies.json`，
  随后 `publish.sh` 重拼时把标题覆盖回旧版并发布了出去
- 稳妥顺序：**等所有检索产出都落地（且检索方已结束）→ 拼装 → 审校 → 发布**。
  发布后若又收到检索方补写，重新拼装并复核一次再提交


## 数据格式

```jsonc
{
  "date": "2026-09-14",
  "reportName": "AI 晨报",
  "source": "AI HOT",
  "canonical": "https://aihot.virxact.com/daily/2026-09-14",
  "eyebrow": "AI HOT · 每日晨报",
  "focusNote": "侧重方向：AI Coding 与 具身智能",
  "windowStart": "2026-09-08T00:00:00+08:00",
  "windowEnd":   "2026-09-14T23:59:00+08:00",
  "focusWindowDays": 3,      // focus 板块的新鲜度上限
  "generalWindowDays": 7,    // 其余板块的上限
  "highlights": ["本期主线一", "本期主线二"],   // 渲染成「📌 本期主线」卡片
  "sections": [
    {
      "label": "AI Coding",
      "focus": true,          // true → 走 3 天窗口，并在 validate 里单独标注
      "hint": "每日焦点 · 近 3 天",
      "items": [
        {
          "n": 1,             // 可省略：渲染时会按顺序全局重排
          "title": "…",
          "summary": "…【值得关注】…",     // 校验会要求这句解读
          "summaryFull": "…",             // 省略则回退为 summary
          "sourceName": "Reuters",
          "sourceUrl": "https://具体文章链接",   // 首页会被警告，重复会被判错
          "publishedAt": "2026-09-13T08:00:00.000Z"   // ISO8601 UTC
        }
      ]
    }
  ]
}
```

`total` 不需要手填（会被重算）。板块与顺序默认对齐 8 板块骨架：
AI Coding / 具身智能 / 一周大事 / Anthropic（A社）/ OpenAI / Gemini（谷歌）/
Gemini · 额度与重置信号 / Tibo · Codex 额度重置信号。

> 2026-12 起新增两个 Gemini 板块：`gemini`（模型能力与产品）与 `gemini_quota`
> （额度/限流/重置信号，规格对齐 Tibo 栏）。原始产出分别是
> `data/raw/gemini.json` 与 `data/raw/gemini_quota.json`。

## validate 会检查什么

**错误（阻断交付）**：`date` 不匹配、板块为空、缺必填字段、`sourceUrl` 非 http(s)、URL 重复、
`publishedAt` 不可解析、**超出新鲜度窗口**、**与最近 7 天内某期重复（同一来源链接）**、
`total` 与实际条数不一致。

**警告（提示但放行）**：标题过长、标题重复、来源是首页而非具体文章、摘要缺少【值得关注】、
摘要长度异常、`publishedAt` 晚于报告日、板块骨架与默认不一致、
**与最近 7 天内某期标题高度相似（≥62%）**。

### 跨期查重（`dupLookbackDays`，默认 7 天）

分板块检索时最容易犯、又最难靠人工发现的错误，是同一件事被连着两天写进不同期，
或同一篇文章同时出现在两个板块。`validate` 会拿本期与最近 7 天的 `data/*.json` 逐条比对：

- **同一 `sourceUrl` → 错误**（就是同一件事又报了一遍）
- **标题相似度 ≥62% → 警告**（请人工确认是否同一事件）

发现重复时优先换掉较弱的那一条，而不是删掉了事。

> `check-links` 对每个链接先发 HEAD，失败再用 GET 复核。部分站点（如 `m.ithome.com`）
> 不支持 HEAD 会对 HEAD 直接返回 404 而 GET 正常，只发 HEAD 会造成误报。

## 报告页特性

单文件 HTML、零外部请求、可离线打开。在原设计基础上加了：

- **📌 本期主线**卡片（来自 `highlights`）
- **搜索过滤**：多关键词、空格分隔、`/` 聚焦、`Esc` 清空；板块计数随过滤变成 `命中/总数`
- **深色模式**：跟随系统 + `◐` 手动切换（`localStorage` 记忆）
- **新鲜度徽标**：每条显示 `窗口内` / `N 天前`
- **条目永久链接**：序号即锚点（`#n12`），`target` 高亮
- **打印样式**：隐藏导航与按钮，双栏排版，可直接存 PDF
- **回到顶部**、Hero 统计可点击跳转、`meta description` / Open Graph

## 日常节奏

1. 检索：聚焦板块只取报告日前 1–3 天，其余板块取 7 天窗口
2. 写 `data/YYYY-MM-DD.json`
3. `python3 tools/newspipe.py all --date YYYY-MM-DD`
4. `node tools/selftest.js AI新闻速览_YYYY-MM-DD.html`
5. 交付 HTML 路径（`index.html` 会自动把新一期排在最前）
