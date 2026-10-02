# product-skills-plugin

這個 repo 只做一件事：把 [Francescatai/product-skills](https://github.com/Francescatai/product-skills) 已合併到 main 的版本，包成**一個** plugin，讓 claude.ai 自動同步。來源、測試與驗證紀錄都在 product-skills，這裡不改 skill 內容。

- marketplace：`.claude-plugin/marketplace.json`，名稱 `product-skills`
- plugin：`plugins/product-skills/`，七支 skill 在 `skills/` 下，內容等於 product-skills 該版來源經 `suite.py package` 打包、解開後的檔案
- 目前版本：見 `plugins/product-skills/.claude-plugin/plugin.json` 的 `version`

## 手動上傳（目前使用的做法）

帳號沒有 **Add marketplace** 時，每次發版上傳一個整包。ZIP 已經在 repo 裡，不必自己打：

1. 取 `releases/<版本>/product-skills-<版本>.zip`（最新版本見 `plugins/product-skills/.claude-plugin/plugin.json`）。核對雜湊：`cd releases/<版本> && shasum -a 256 -c SHA256SUMS`。
2. claude.ai 的 **Upload plugin** 上傳這個 ZIP；第一次上傳確認七支都在之後，再移除以前逐支上傳的 7 個 product-* plugin。
3. 之後升版時上傳新 ZIP、移除舊版 `product-skills`，同一時間只留一份。

## 一次性設定（claude.ai，自動同步；帳號有 Add marketplace 時）

1. claude.ai → **Customize > Plugins > Add > Add marketplace**，輸入 `Francescatai/product-skills-plugin`。
2. 依提示連結 GitHub，並讓 Claude GitHub App 可以存取這個 repo（私有 repo 需要）。
3. 打開這個 marketplace 的 **Sync automatically**，加入 `product-skills` plugin。
4. 確認新 plugin 出現、七支 skill 都在之後，再把以前逐支上傳的 7 個 product-* plugin 各自 **Remove**。先刪舊的會有一段時間沒有 skill；兩份並存太久，product-skills 0.2.13 起的步驟 1 會因為同名不同內容而停下請你選。
5. Claude Code 下次啟動時會把它同步成 `product-skills@synced`；本機不要再另外安裝 product-* skill。

## 發版

ZIP 只放在這個 repo，不放在 product-skills。每個版本只存一份整包 ZIP：`releases/<版本>/product-skills-<版本>.zip` 與 `SHA256SUMS`。`archive/product-skills-dist/` 是 0.1.0 到 0.2.14 的歷史逐支 ZIP（從 product-skills `b1fcd28` 的 `dist/` 搬來），不被 marketplace 使用，不再增加。

流程：

1. 在 product-skills 把新版合併到 `main`（版號在 `skill-registry.json`）。
2. 在本 repo 的 `main` 上、工作樹乾淨時：

   ```bash
   scripts/release.sh ../product-skills 0.2.15
   ```

3. 腳本會開 `release/0.2.15` 分支並建立 PR（`release: product-skills 0.2.15`）。檢查後合併，marketplace 才會看到新版。
4. 要手動上傳時，用合併後的 `releases/0.2.15/product-skills-0.2.15.zip`（見上節）。

`release.sh` 做的事：

- 檢查工作樹乾淨、在 `main` 且與 `origin/main` 同一個 commit（`--dry-run` 只警告）、`release/<版本>` 與 `releases/<版本>` 都不存在，且 product-skills `origin/main` 的 `skill-registry.json` 版本等於 `<版本>`；任一不符就停下並說明原因。
- 只讀 product-skills 的 `origin/main`（`git archive` 匯出到暫存目錄），不讀工作樹，所以還沒合併的分支不會被發布。
- 在匯出的來源上跑 `python3 -B scripts/suite.py package --output <暫存>`（唯一的打包者，會排除 `agents/` 等 Codex 專用檔），解開後整個換掉 `plugins/product-skills/skills/`。
- 把 `plugin.json` 的 `version` 改成同一版（`version` 有設定時 Claude Code 只在版號變動時才更新，所以每次發版都要跑腳本，不要只手改檔案）；marketplace 清單沒有版號，不用改。
- `claude plugin validate`，再呼叫 `scripts/pack.sh` 產生 `releases/<版本>/product-skills-<版本>.zip` 並寫 `SHA256SUMS`。
- 建分支、commit、push、`gh pr create`。

換進 skills/ 之後任何一步失敗，腳本會還原 `plugins/`、清掉 `releases/` 的未追蹤檔並印出回滾內容；commit 之後不回滾。

`scripts/release.sh --dry-run <路徑> <版本>` 做完前四步、印出變更後還原，不建分支也不推送。`scripts/pack.sh [輸出目錄]` 可單獨使用：不給輸出目錄時輸出到暫存目錄並印出路徑（不會動已提交的 `releases/`）；目標 ZIP 已存在時拒絕覆蓋。`release.sh` 會明確傳 `releases/<版本>/`。

`pack.sh` 的 ZIP 位元組可重現：複製到暫存目錄、固定 mtime 與權限、檔名排序，再用 `zip -X -D` 打包，同一份 plugin 內容在任何機器上得到同一個雜湊。需要本機有 `claude`、`zip`、`unzip`、`gh`、Python 3。

## 核對

比內容，不比版號。對照 product-skills 某版的來源重打包：

```bash
d=$(mktemp -d) && git -C ../product-skills archive origin/main | tar -x -C "$d" \
  && (cd "$d" && python3 -B scripts/suite.py package --output "$d/zips") \
  && for z in "$d"/zips/*.zip; do unzip -q "$z" -d "$d/skills"; done \
  && diff -r "$d/skills" plugins/product-skills/skills
```

## 未驗證

- 個人方案能不能使用 **Add marketplace** 與 **Sync automatically**，文件沒有明寫；接上後才知道。
- claude.ai 多久同步一次 GitHub、Claude Code 的 skill 會顯示成什麼名稱（預期 `product-skills:product-implement`），都要接上後確認。
- Codex 不從這裡安裝；`~/.codex/skills` 仍另外更新。
