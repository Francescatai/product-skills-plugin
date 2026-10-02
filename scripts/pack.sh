#!/usr/bin/env bash
# 把 plugins/product-skills 打成一個 ZIP（claude.ai 的 Upload plugin 用）。
# 用法：scripts/pack.sh [輸出目錄，預設 releases/<版本>]
# 位元組可重現：先複製到暫存目錄，固定 mtime 與權限、檔名排序，再用 zip -X 打包。
# 同一份 plugin 內容在任何機器上得到相同的 ZIP（mtime 用本地時區的固定值，DOS 時間戳不含時區）。
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
plugin="$root/plugins/product-skills"
version=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['version'])" "$plugin/.claude-plugin/plugin.json")
out=${1:-$root/releases/$version}
mkdir -p "$out"
out=$(cd "$out" && pwd)
zip="$out/product-skills-${version}.zip"

claude plugin validate "$plugin" >/dev/null

stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
(cd "$plugin" && find .claude-plugin skills -type f ! -name '.DS_Store' -print0 | while IFS= read -r -d '' f; do
  mkdir -p "$stage/$(dirname "$f")" && cp "$f" "$stage/$f"
done)
find "$stage" -type d -exec chmod 755 {} +
find "$stage" -type f -exec chmod 644 {} +
find "$stage" -exec touch -t 202001010000 {} +

rm -f "$zip"
(cd "$stage" && find .claude-plugin skills -type f | LC_ALL=C sort | zip -qX -D "$zip" -@)
echo "$zip"
