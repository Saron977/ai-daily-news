#!/usr/bin/env bash
# 可选排版 QA：headless Chrome 截首屏（默认流程不跑，改模板/怀疑版式时用）
#
#   tools/shot.sh                # 今天
#   tools/shot.sh 2026-11-23     # 指定日期
#   -> .tmp/shot-2026-11-23.png
set -euo pipefail
cd "$(dirname "$0")/.."

DATE="${1:-$(date +%F)}"
HTML="AI新闻速览_${DATE}.html"
[ -f "$HTML" ] || { echo "✗ 没有 $HTML" >&2; exit 2; }

mkdir -p .tmp
OUT=".tmp/shot-${DATE}.png"
PROFILE="$(mktemp -d)"
trap 'rm -rf "$PROFILE"' EXIT

"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --headless=new --disable-gpu --no-sandbox --hide-scrollbars \
  --user-data-dir="$PROFILE" --window-size=1280,2400 \
  --screenshot="$PWD/$OUT" "file://$PWD/$HTML" >/dev/null 2>&1

echo "$OUT"
