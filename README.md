# product-skills-plugin

這個 repo 只做一件事：把 [Francescatai/product-skills](https://github.com/Francescatai/product-skills) 已合併到 main 的版本，包成**一個** plugin，讓 claude.ai 自動同步。來源、測試與驗證紀錄都在 product-skills，這裡不改 skill 內容。

- marketplace：`.claude-plugin/marketplace.json`，名稱 `product-skills`
- plugin：`plugins/product-skills/`，七支 skill 在 `skills/` 下，內容等於 product-skills `dist/<版本>/claude/*.zip` 解開後的檔案
- 目前版本：見 `plugins/product-skills/.claude-plugin/plugin.json` 的 `version`

## 手動上傳（目前使用的做法）

帳號沒有 **Add marketplace** 時，每次發版上傳一個整包：

```bash
scripts/sync.sh ../product-skills <版本>   # 換成該版內容
scripts/pack.sh                            # 產生 ~/Downloads/product-skills-<版本>.zip
```

claude.ai 上傳這個 ZIP（**Upload plugin**）；第一次上傳確認七支都在之後，再移除以前逐支上傳的 7 個 product-* plugin。之後升版時上傳新 ZIP、移除舊版 `product-skills`，同一時間只留一份。

## 一次性設定（claude.ai，自動同步；帳號有 Add marketplace 時）

1. claude.ai → **Customize > Plugins > Add > Add marketplace**，輸入 `Francescatai/product-skills-plugin`。
2. 依提示連結 GitHub，並讓 Claude GitHub App 可以存取這個 repo（私有 repo 需要）。
3. 打開這個 marketplace 的 **Sync automatically**，加入 `product-skills` plugin。
4. 確認新 plugin 出現、七支 skill 都在之後，再把以前逐支上傳的 7 個 product-* plugin 各自 **Remove**。先刪舊的會有一段時間沒有 skill；兩份並存太久，product-skills 0.2.13 起的步驟 1 會因為同名不同內容而停下請你選。
5. Claude Code 下次啟動時會把它同步成 `product-skills@synced`；本機不要再另外安裝 product-* skill。

## 發版

product-skills 的新版合併到 main 之後：

```bash
scripts/sync.sh ../product-skills 0.2.13
git add -A && git commit -m "release: product-skills 0.2.13" && git push
```

`sync.sh` 只從 product-skills 的 `origin/main` 讀 ZIP，不讀工作樹，所以還沒合併的分支不會被發布。它會整個換掉 `skills/`，並把 `plugin.json` 的 `version` 改成同一版。`version` 有設定時，Claude Code 只在版號變動時才更新，所以每次發版都要跑這支腳本，不要只手改檔案。

## 核對

比內容，不比版號（同版號的 ZIP 可能被覆蓋，見 product-skills #38）：

```bash
d=$(mktemp -d) && for z in ../product-skills/dist/0.2.13/claude/*.zip; do unzip -q "$z" -d "$d"; done && diff -r "$d" plugins/product-skills/skills
```

## 未驗證

- 個人方案能不能使用 **Add marketplace** 與 **Sync automatically**，文件沒有明寫；接上後才知道。
- claude.ai 多久同步一次 GitHub、Claude Code 的 skill 會顯示成什麼名稱（預期 `product-skills:product-implement`），都要接上後確認。
- Codex 不從這裡安裝；`~/.codex/skills` 仍另外更新。
