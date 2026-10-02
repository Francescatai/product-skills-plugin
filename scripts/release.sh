#!/usr/bin/env bash
# 發版的單一入口：把 product-skills 已合併到 main 的某一版做成 release PR。
# 用法：scripts/release.sh [--dry-run] <product-skills 路徑> <版本>
#
# 做的事（全部在本機，最後才推送）：
#   1. 檢查：工作樹乾淨、在 main（--dry-run 只警告）、release/<版本> 與 releases/<版本> 都還不存在、
#      product-skills origin/main 的 skill-registry.json 版本等於 <版本>。
#   2. 把 origin/main 匯出到暫存目錄（不讀工作樹），在那裡跑 suite.py package 產生逐支 ZIP
#      （suite.py 是唯一的打包者，會排除 agents/ 等 Codex 專用檔），解開換進 plugins/product-skills/skills/。
#   3. plugin.json 的 version 改成 <版本>；claude plugin validate。
#   4. scripts/pack.sh 打成 releases/<版本>/product-skills-<版本>.zip，寫 releases/<版本>/SHA256SUMS。
#   5. 建分支 release/<版本>、commit、push、gh pr create（標題 release: product-skills <版本>）。
# 不再讀 product-skills 的 dist/（那裡已不放 ZIP）。
# --dry-run：做完 1–4 並印出變更，然後還原，不建分支、不 commit、不 push。
# 失敗回滾：換進 skills/ 之後任何一步失敗（claude plugin validate、pack.sh、建分支、commit…），
# 都會還原 plugins/ 並清掉 releases/（進場時工作樹已確認乾淨，所以安全）；commit 成功之後不回滾。
set -euo pipefail

dry=0
if [ "${1:-}" = "--dry-run" ]; then dry=1; shift; fi
src=${1:?用法：scripts/release.sh [--dry-run] <product-skills 路徑> <版本>}
version=${2:?需要版本，例如 0.2.15}
fail() { echo "錯誤：$*" >&2; exit 1; }

[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "版本格式要是 x.y.z：${version}"
root=$(cd "$(dirname "$0")/.." && pwd)
plugin="$root/plugins/product-skills"
skills="$plugin/skills"
manifest="$plugin/.claude-plugin/plugin.json"
branch="release/$version"
release_dir="$root/releases/$version"
zipname="product-skills-${version}.zip"

# --- 1. 檢查 -------------------------------------------------------------
[ -z "$(git -C "$root" status --porcelain)" ] || fail "工作樹不乾淨，先 commit 或 stash"
current=$(git -C "$root" rev-parse --abbrev-ref HEAD)
if [ "$current" != main ]; then
  [ "$dry" = 1 ] && echo "警告：目前在 ${current}，不是 main（--dry-run 才允許）" >&2 || fail "要在 main 上發版，目前在 ${current}"
fi
git -C "$root" fetch -q origin main || fail "git fetch origin main 失敗，無法確認本機 main 是否最新"
if [ "$(git -C "$root" rev-parse HEAD)" != "$(git -C "$root" rev-parse origin/main)" ]; then
  msg="本機 HEAD 與 origin/main 不同（落後、領先或分叉）；先 git pull --ff-only 或推送後再發版"
  [ "$dry" = 1 ] && echo "警告：${msg}（--dry-run 只警告）" >&2 || fail "$msg"
fi
git -C "$root" show-ref --verify --quiet "refs/heads/$branch" && fail "本機已有分支 $branch"
if [ "$dry" = 0 ]; then
  git -C "$root" ls-remote --exit-code --heads origin "$branch" >/dev/null 2>&1 && fail "遠端已有分支 $branch"
  command -v gh >/dev/null || fail "需要 gh（GitHub CLI）"
fi
[ ! -e "$release_dir" ] || fail "releases/$version 已存在；發出去的版本不覆寫"

git -C "$src" fetch -q origin main
src_commit=$(git -C "$src" rev-parse origin/main)
registry_version=$(git -C "$src" show origin/main:skill-registry.json | python3 -c "import json,sys; print(json.load(sys.stdin)['version'])")
[ "$registry_version" = "$version" ] || fail "product-skills origin/main 的版本是 ${registry_version}，不是 ${version}（還沒合併，或版本打錯）"

# --- 2. 匯出 origin/main、打包、換進 skills/ ------------------------------
tmp=$(mktemp -d)
needs_rollback=0   # 1 = plugins/ 或 releases/ 已被動過、尚未 commit
created_branch=0
rollback() {
  local rc=$?
  rm -rf "$tmp"
  if [ "$rc" -ne 0 ] && [ "$needs_rollback" = 1 ]; then
    echo "失敗（結束碼 ${rc}），回滾：" >&2
    git -C "$root" reset -q HEAD -- plugins releases 2>/dev/null || true
    git -C "$root" checkout -q -- plugins 2>/dev/null || true
    git -C "$root" clean -qfd plugins releases 2>/dev/null || true
    echo "  - 已還原 plugins/（git checkout -- plugins）" >&2
    echo "  - 已清除 plugins/ 與 releases/ 下未追蹤的檔案（含 releases/${version}/）" >&2
    if [ "$created_branch" = 1 ]; then
      git -C "$root" checkout -q "$current" 2>/dev/null && git -C "$root" branch -q -D "$branch" 2>/dev/null \
        && echo "  - 已刪除尚未 commit 的分支 ${branch}，回到 ${current}" >&2
    fi
    echo "  工作樹狀態：$(git -C "$root" status --porcelain | wc -l | tr -d ' ') 個變更" >&2
  fi
}
trap rollback EXIT
trap 'exit 130' INT TERM
mkdir "$tmp/export"
git -C "$src" archive origin/main | tar -x -C "$tmp/export"
(cd "$tmp/export" && python3 -B scripts/suite.py package --output "$tmp/zips" >/dev/null)
for zip in "$tmp"/zips/*.zip; do unzip -q "$zip" -d "$tmp/skills"; done
needs_rollback=1
rm -rf "$skills"
mv "$tmp/skills" "$skills"

# --- 3. 升版、驗證 --------------------------------------------------------
python3 - "$manifest" "$version" <<'PY'
import json, sys
path, version = sys.argv[1], sys.argv[2]
data = json.load(open(path, encoding="utf-8"))
data["version"] = version
open(path, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
PY
claude plugin validate "$plugin" >/dev/null

# --- 4. 整包 ZIP 與雜湊 ---------------------------------------------------
"$root/scripts/pack.sh" "$release_dir" >/dev/null   # 明確給輸出目錄（pack.sh 單獨執行時預設是暫存目錄）
(cd "$release_dir" && { shasum -a 256 "$zipname" 2>/dev/null || sha256sum "$zipname"; } > SHA256SUMS)
echo "來源：product-skills origin/main $src_commit"
cat "$release_dir/SHA256SUMS"
git -C "$root" status --short

if [ "$dry" = 1 ]; then
  git -C "$root" checkout -q -- plugins
  git -C "$root" clean -qfd plugins releases
  needs_rollback=0
  echo "--dry-run：已還原，沒有建分支、commit 或 push"
  exit 0
fi

# --- 5. 分支、commit、push、PR -------------------------------------------
git -C "$root" checkout -q -b "$branch"
created_branch=1
git -C "$root" add -A plugins releases
git -C "$root" commit -q -m "release: product-skills $version" -m "來源：Francescatai/product-skills origin/main $src_commit"
needs_rollback=0   # 已 commit；之後 push/PR 失敗只重試那一步，不動 commit
git -C "$root" push -u origin "$branch"
body="product-skills ${version}（來源 commit \`${src_commit}\`）。

- \`plugins/product-skills/skills/\` 由 product-skills \`origin/main\` 匯出後以 \`suite.py package\` 重打包取代
- \`plugin.json\` version → $version
- \`releases/$version/$zipname\` 與 \`SHA256SUMS\`（上傳 claude.ai 用）

\`\`\`
$(cat "$release_dir/SHA256SUMS")
\`\`\`"
gh pr create --base main --head "$branch" --title "release: product-skills $version" --body "$body"
