# 歷史逐支 ZIP（封存）

`0.1.0` 到 `0.2.14` 的 `<版本>/claude/*.zip`，是 [product-skills](https://github.com/Francescatai/product-skills) 在 commit `b1fcd28`（0.2.14 合併後的 `main`）時 `dist/` 底下的檔案，逐位元組原樣搬過來；product-skills 之後不再存放 ZIP。

- 每個版本七支逐 skill 的 ZIP（`product-<名稱>.zip`），由 `suite.py package` 產生。
- 這些檔案只是歷史紀錄，**marketplace 與 claude.ai 都不使用**；plugin 內容在 `plugins/product-skills/`，整包 ZIP 在 `releases/<版本>/`。
- 核對用：`git -C <product-skills> archive b1fcd28 dist | tar -x -C <暫存> && diff -r <暫存>/dist archive/product-skills-dist`（除了本 README 以外應無差異）。
