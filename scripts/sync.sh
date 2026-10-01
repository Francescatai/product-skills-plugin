#!/usr/bin/env bash
# 把 product-skills 某一版的 Claude ZIP 換進這個 plugin，並把 plugin.json 的 version 改成同一版。
# 用法：scripts/sync.sh <product-skills 路徑> <版本>
# 只接受已合併到 main 的版本：ZIP 一律從 product-skills 的 main 讀，不讀工作樹。
set -euo pipefail

src=${1:?需要 product-skills 路徑}
version=${2:?需要版本，例如 0.2.13}
root=$(cd "$(dirname "$0")/.." && pwd)
skills="$root/plugins/product-skills/skills"
manifest="$root/plugins/product-skills/.claude-plugin/plugin.json"

git -C "$src" fetch -q origin main
zips=$(git -C "$src" ls-tree --name-only "origin/main" "dist/$version/claude/" | grep '\.zip$' || true)
[ -n "$zips" ] || { echo "origin/main 沒有 dist/$version/claude/*.zip" >&2; exit 1; }

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for zip in $zips; do
  git -C "$src" show "origin/main:$zip" > "$tmp/$(basename "$zip")"
  unzip -q "$tmp/$(basename "$zip")" -d "$tmp/skills"
done

rm -rf "$skills"
mv "$tmp/skills" "$skills"
python3 - "$manifest" "$version" <<'PY'
import json, sys
path, version = sys.argv[1], sys.argv[2]
data = json.load(open(path, encoding="utf-8"))
data["version"] = version
open(path, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
PY

echo "已換成 ${version}："
grep -m1 'version:' "$skills"/*/SKILL.md
git -C "$root" status --short
