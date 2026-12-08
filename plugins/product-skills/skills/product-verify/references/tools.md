# 輔助腳本

這些腳本都只讀檔案或 JSON、只報告、不連網、不改檔；用不用由當次任務決定，沒有用就照實寫「未使用」。腳本通過只證明它檢查的那一項。

| 要查什麼 | 腳本 | 重點 |
|---|---|---|
| main 最新 push CI 是綠、紅、未啟動還是未知 | [main CI 狀態](../assets/main_ci_status.py) | 讀 `gh run view <id> --json status,conclusion,jobs,headSha`，以 `--head <main 目前 commit>` 確認該次執行屬於目前的 main；沒有對應目前 commit 的執行（例如額度用盡沒跑）判未知。紅或未知時回報不得寫「可合併」；本次變更正是修復該紅燈時註明 |
| 未啟動或未知時的替代 | `scripts/local-ci.sh`（本 repo） | 在本機容器依專案 CI 設定等價執行，結果標為替身重現，不寫成 main 已綠 |
| CI 失敗的 job 是什麼類別 | [CI 失敗分類](../assets/ci_failure_classify.py) | 讀 `gh run view <id> --json jobs`（標註文字只當資料）：「未啟動（帳務）」可不處理；「真失敗」每筆列追蹤（issue 或 PR 編號，無則寫「無追蹤」並建議開票，不自動開）；已知修法 commit 用 `--fix-commit` 確認是否在遠端分支，不在就寫「未推送」仍算未修 |
| 多個 PR 並行時能不能合併 | [合併前檢查](../assets/merge_precheck.py) | 是否已 rebase、共享序號（決策編號、遷移 head、前端資料庫版本號）是否撞號、同批 PR 是否改同一檔；沒有設定序號資源就寫「未檢查序號」，不當通過 |
| PR 本文有沒有寫 skill 路徑與版本 | [PR 本文檢查](../assets/pr_body_check.py) | 只證明有寫，不證明已載入 |
| PR 本文有沒有留下沒修的審查項 | [遺留項檢查](../assets/pr_leftover_check.py) | 「未修、沒修、未處理、留待、遺留、這次沒做」的句子必須寫「需人為判斷：<原因>」或引用使用者的決定，只有「範圍外」區段可以改寫成負責的票號；已修、否定句（沒有遺留項）、程式碼區塊不算。`--allow <正規表示式>` 略過專案長期有效的決定（例如不追 CI）。不判斷理由是否屬實、票是否存在 |
| 專案接上了哪些關卡、各處 skill 副本是哪一版 | [採用檢查](../assets/adoption_check.py) | 唯讀、只用標準庫、不連網：列出各 `product-*` 副本的本文版本行、frontmatter 版本、內容雜湊，加 `--reference` 時標明內容是否與來源相同及差異檔名；並掃描 hook 設定、CI、`scripts/*.sh`、`package.json` 找出五道關卡腳本的引用（已引用附檔案與行號／已引用但不擋／只有檔案／無法判定／未接線）。每項都只是靜態證據，不代表有跑或通過；沒接線本身不是違規，`--require boundaries,crap` 才會把未接線列為失敗。家目錄的 skill 目錄要用 `--skills-dir` 明示；改名的關卡用 `--alias crap=路徑` 指定 |
| 證據還對不對得上目前的 PR | [證據檢查](../assets/evidence_check.py) | 證據另記 `evidence.json`（路徑、sha256、產生時的 head 與 base SHA、命令）；沒記版本、head 或 base 變動（含合併 main）都標過期並列出要重跑的項目，只重跑子集不使其餘有效，PR 本文只放有效證據；不上傳、不重跑。加 `--criteria <接受條件編號清單>` 時，每條要有一筆有效證據在 `proves` 宣告對應、`expect` 寫預期畫面文字、`text` 指向擷取的畫面文字檔且內含該文字，否則列入 `uncovered`；錄影演成功流程卻要證明失敗條件時，擷取文字找不到失敗字樣，會被擋下 |
| 新專案要先設定哪些共享序號 | [序號偵測](../assets/sequence_detect.py) | 掃描 git 追蹤的檔案，列出像共享序號的候選（文件裡的編號標題、遷移樹 head 數、程式裡的 `.version(N)`），產生 merge_precheck 的設定**草稿**給人確認，不自動套用；找不到就明說 `none_found`，專案確認真的沒有時在設定寫 `{"no_shared_sequences": true}`，合併前檢查會照實寫出，不再顯示「未檢查序號」 |
