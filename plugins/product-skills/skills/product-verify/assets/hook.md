# 驗收關卡接線：本機優先，不靠 CI

雲端 CI 可能沒額度而整批不跑，所以這些檢查要在本機、動手的當下就能擋。CI 只當選配的第二道。本檔是範例，不是安裝授權：套件不自行修改使用者的 hook、sandbox 或受管設定；hook 可以被擁有該環境的人關掉，不能宣稱不可繞過。

## 各檢查掛在哪裡

| 檢查 | 看的是 | 本機掛點 |
|---|---|---|
| [PR 本文遺留項](pr_leftover_check.py)、[PR 本文版本行](pr_body_check.py) | PR 本文，不是 repo 檔案 | 攔 `gh pr create`／`gh pr edit` 的 PreToolUse hook（下方），或開 PR 前手動跑 |
| [證據新鮮度與對應接受條件](evidence_check.py) | 專案的證據清單檔 | 專案已有的本機總檢查腳本（例如 `check.sh` 或 `make check`）或 pre-push hook；`--criteria` 要求 e2e 先擷取畫面文字 |
| 規則表（product-implement 的 `rule_table_check.py`） | 專案的規則表檔 | 同上 |

## 攔開 PR 的 hook

[pr_body_hook.py](pr_body_hook.py) 從 stdin 讀 hook 的 JSON，只處理 `gh pr create`／`gh pr edit`：有 `--body-file`／`-F` 就讀該檔，沒有就檢查整段命令文字（含內嵌的 `--body` 與 heredoc）。有違規就退出 2 並把違規列在 stderr，讓代理修完再開。不是 PR 命令、讀不到 hook 輸入時放行。指名的本文檔讀不到時拒絕。

Claude Code 的設定範例（放進專案的 `.claude/settings.json`，路徑換成實際位置）：

```json
{
  "hooks": {
    "PreToolUse": [{
      "matcher": "Bash",
      "hooks": [{
        "type": "command",
        "command": "python3 -I /path/to/product-verify/assets/pr_body_hook.py --allow 'CI'",
        "timeout": 30
      }]
    }]
  }
}
```

- `--allow <正規表示式>` 略過專案長期有效的決定，例如「不追 CI」寫成 `--allow 'CI'`。
- `--require-skill-line` 另外要求本文有「skill 路徑＋版本」一行（`pr_body_check.py`）；沒有採用這一行的專案先不要加，否則每個 PR 都會被擋。
- 用 `python3 -I` 執行，不從工作目錄載入替代模組；腳本與同目錄的檢查腳本要放在一起。
- 其他代理（例如 Codex）的 hook 設定格式不同，依該版本的官方說明接；沒接 hook 時，人工在開 PR 前跑 `python3 -I pr_leftover_check.py <本文檔>`。

## 雲端 session 與 Claude Project 的雲端執行緒

依 Claude Code 官方文件（2026-12-06 查）：

- 一般雲端 session：repo 內提交的 `.claude/settings.json` 的 hook 會執行；但 `~/.claude` 與本機安裝的插件不會帶過去。所以 hook 指令要指向 repo 內的腳本（例如 `$CLAUDE_PROJECT_DIR/<專案放關卡副本的目錄>/pr_body_hook.py`），不能指向插件快取路徑。
- **Claude Project 裡的雲端執行緒：repo 的 `.claude/settings.json` 的 hook 不會執行。** 上面的 hook 範例在那裡沒有作用。改走 repo 內的腳本：掛進專案本機的總檢查（例如 `check.sh` 或 `make check`），並在專案的 AGENTS.md 或 CLAUDE.md 要求開 PR 前對 PR 本文跑 `pr_leftover_check.py`、送出要使用者決定的題目前對草稿跑 `question_check.py`。這靠代理遵守，不是強制擋下。
- 文件沒有說明的事要在雲端自己驗證：`AskUserQuestion` 會不會觸發 PreToolUse、AGENTS.md 會不會載入（用 `/context` 看）、執行檔是不是叫 `python3`（用 `command -v python3`）。
- 把檢查腳本複製進 repo 時，在旁邊記下來源版本與雜湊（例如放在關卡副本目錄的 `SOURCES.md`），否則副本漂移看不出來。

## 限制

- 這個 hook 只攔得到代理用 shell 呼叫的 `gh pr create`／`gh pr edit`；在網頁上手動開 PR 或用其他工具不經過它。
- 只檢查文字樣式，不判斷理由是否屬實、票是否存在。
- 範例未在真實的 Claude Code 工作階段上跑過；測試涵蓋的是腳本對 hook JSON 的處理，不是 Claude Code 是否照這個設定呼叫它。
