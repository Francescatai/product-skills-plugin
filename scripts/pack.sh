#!/usr/bin/env bash
# 把 plugins/product-skills 打成一個 ZIP，供 claude.ai 的 Upload plugin 手動上傳。
# 用法：scripts/pack.sh [輸出目錄，預設 ~/Downloads]
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
plugin="$root/plugins/product-skills"
out=${1:-$HOME/Downloads}
version=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['version'])" "$plugin/.claude-plugin/plugin.json")
zip="$out/product-skills-${version}.zip"

claude plugin validate "$plugin" >/dev/null
rm -f "$zip"
(cd "$plugin" && zip -qrX "$zip" .claude-plugin skills -x '*.DS_Store')
echo "$zip"
