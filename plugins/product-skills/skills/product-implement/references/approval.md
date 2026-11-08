# 開工核准：先確認有授權，再讓 AI 動手

只有目標專案已配置本檢查器時才使用。本檔不是安裝授權，不自行修改使用者的 hook、信任紀錄、sandbox 或受管設定。未配置時維持 SKILL.md 的人工確認停點；不能因為套件附了腳本就宣稱已擋住未核准寫入。

執行檔為 [approval_gate.py](../assets/approval_gate.py)，同一支程式供操作者的啟動前檢查與工具 hook 使用。

## 為什麼這樣分

| 做法 | 原因 | 仍有什麼風險 |
|---|---|---|
| 你保管政策與核准，AI 只拿施工副本 | 避免 AI 自己改規則或偽造核准 | 必須由 host 真正限制寫入，另一個目錄或 chmod 本身不夠 |
| 啟動前查一次，工具動手前再查 | 防止只靠提示詞記得停下，也能發現中途改版 | hook 可以被關閉的環境，不能宣稱不可繞過 |
| 核准綁圖、政策、任務及執行程式版本 | 舊設計的核准不能套到新設計 | 改版後需要重新核對證據，不能用 worker 回報的「通過」代替 |
| 自動放行留下依據與抽樣狀態 | 小事可少打斷人，但事後仍追得到原因 | 風險分類仍由操作者確認，程式不猜程式碼是否影響資安或產品行為 |
| 每次放行及寫收據後重新測試現有控制檔案 | 目錄不能新增檔案，不代表既有核准檔不能覆寫；替換檔案後也可能失去保護 | 會增加 launcher 子程序與探針耗時，逾時仍拒絕，不沿用舊成功結果 |

```mermaid
flowchart LR
  U["你：保管政策與核准"] --> G["共同的核准檢查器"]
  R["開工入口：先檢查"] --> G
  W["AI 的隔離施工副本：動手前再檢查"] --> G
  G --> D["缺核准、改版或保護不足：擋下"]
  G --> A["條件完整：放行並記錄原因"]
```

這是操作說明；需要使用者確認設計時，仍交付畫好的圖。圖旁用白話說清楚「要解決什麼、為什麼這樣分、可能失敗在哪裡」，不要只放工具或模組名稱。

## 控制資料放哪裡

政策的權威來源在操作者 checkout 的 `.product-control/policy.json`，由使用者維護。worker 是另一份隔離 checkout，不共享這份目錄的寫入權限。任務與收據放外部控制目錄，例如 `~/.local/share/product-skills/approvals/<repo-id>/<task-id>/`；實際位置由操作者明確指定。不要把收據放進 worker 的 `/tmp` 或其他可寫暫存區。

控制目錄含 `task.json`、`protection.json`、`evidence.json`、需要時的 `approval.json`、`sampling.json`，以及執行中的 `active.json`、`audit.jsonl`。核准含核准人、UTC 時間、repo、範圍，以及圖／政策／任務／執行程式的雜湊。身份是受信任操作者登錄的名稱，**不是新建的登入或數位簽章服務**；防偽邊界依賴 worker 無法寫這些資料。

控制目錄內只放一般控制檔案，不接受符號連結或子目錄。每次放行會以同一 launcher 重新探測當前全部控制檔案，包含核准、關卡證據、保護收據、抽樣結果與 lease／audit；不能只證明目錄無法新增檔案。收據 bytes 不納入圖／政策／任務的版本 binding，避免寫收據讓自己循環失效；收據是否受到保護由當前探針重新確認。

host（負責執行 worker 的環境）必須保護政策、任務與收據、檢查器、Python 執行程式、launcher（把命令放進隔離環境的啟動程式）、hook 及所有影響權限的設定。設定檔、launcher 使用的腳本、可信 graph 程式與架構規則都列入政策 `protected_files`，不能只保護圖檔。launcher 執行檔會自動納入；它載入的其他程式與設定仍須由操作者完整列出。`-I` 讓 Python 不從 worker 的工作目錄或環境變數載入替代套件；不要省略。

政策範例的 `/usr/local/bin/reviewed-worker-sandbox` **是待由操作者接上的 host 介面，不是本套件附帶或自動安裝的程式**。它接受工作目錄與命令，必須對探針和真正工作使用相同的 OS／host 保護。Codex／Claude 的接線方式依已部署版本的官方設定；本套件不偷偷信任 hook，也不替使用者放寬權限。

## 唯一的判定來源

- 固定人審類別：新資料關聯、外鍵、不可逆資料變更、授權或資安、公開契約、新外部依賴、長期架構。七類不可在政策刪除，任何一類都要當前版本的人核准。
- 不屬上述類別且操作者已確認風險時，圖不適用，或由可信 `boundaries.py --graph` 產生且沒有新增違規，再加上宣告範圍內、所需關卡全過，才可自動放行。未知風險不當成零風險。
- `boundaries` 圖的版本資料是受保護的 JSON，必須與可信 graph 命令的實際輸出一致；不能只寫 `origin: boundaries` 就採信。要給人看的 SVG／PNG 另依圖示規則交付。既有違規只能由操作者在 `baseline_violations` 明列，不能把新增違規混進去；必需關卡仍須全過。
- `commands` 是操作者登記的精確 argv 清單。Bash 命令要與其 `shlex.join` 字串一致，不接受換工作目錄或自行改環境。檔案工具只准宣告的路徑；未知或解析不了的工具拒絕。scope 的尾端 `/` 表示目錄範圍，其餘為精確檔名，沒有隱含全專案萬用許可。
- 已接受的具體委派可放 `delegations`，寫 `kind: specific_decision`、`decision`、`choice`、`accepted_by`、`source`。回報保留該依據，不再詢問同一個已裁決選擇；它不代替圖核准，也不豁免固定七類人審。

## 操作者的設定與執行順序

先依 [政策範例](../assets/approval-policy.json)、[任務範例](../assets/approval-task.json) 換成真實路徑、完整基準 commit、風險與命令。範例不能直接當已核准的資料。scope 也要包含允許的測試輸出目錄；`artifacts` 只列未受 Git 追蹤的產物，不能涵蓋任何 tracked 檔案，也不能把會執行的產品程式藏進去。source 雜湊排除這些明列產物，其餘 tracked/untracked 檔案都計入；所有改動仍要符合 scope。

以下每一步由操作者在 worker 可寫範圍外執行，`<gate>` 是已安裝且受保護的 `assets/approval_gate.py`。共同參數省寫為 `<控制參數>`：

```sh
--policy /path/to/operator/.product-control/policy.json --store /path/to/controller/receipts --task task-105
```

1. `python3 -I <gate> register <控制參數> --spec /path/to/operator/task-spec.json`：登記受保護任務。圖不適用時明寫 `{"applicable": false}`；圖適用時填受保護的絕對路徑與 `origin: manual` 或 `boundaries`。
2. `python3 -I <gate> protect <控制參數>`：在**相同 worker sandbox** 執行寫入探針。worker 目錄須可寫；控制檔案須不能以寫入模式開啟、不能改權限，也要驗證無法透過 worker 內的硬連結別名寫入或改權限；其目錄與祖先不能建立檔案或改權限。同 UID 可任意寫的環境會失敗，chmod 0400 也不能假冒 host 保護。探針只開啟既有檔案的寫入存取而不改內容；未隔離時可能成功建立暫存探針後移除，這是明確的部署驗證操作，不是唯讀分析。保護收據採 `protocol: 2`；舊版收據要由操作者重新 protect，不能直接沿用。
3. `python3 -I <gate> attest <控制參數>`：控制器自己在該 host 執行政策中的關卡與 graph 命令。記錄退出碼、來源與輸出雜湊；不讀 worker 自己寫的 passed 檔。關卡若改到產品來源就拒絕，先處理後再重跑；單純明列的產物不算產品來源。
4. 需要人核准時，`python3 -I <gate> approve <控制參數> --by <核准人>`。這必須是操作者在受保護上下文做，不能把操作者身分交給 worker 自己填。
5. `python3 -I <gate> check <控制參數>`：核對現有收據並重新執行當前保護探針，退出 0 才表示這次檢查放行，缺資料、錯版或任何錯誤退出 2。不啟動實作命令，但會透過 launcher 啟動探針並嘗試明示的檔案存取，因此不屬唯讀檢查。
6. `python3 -I <gate> run <控制參數> -- <已登記命令與參數>`：先 check、取得單任務 lease（執行中的授權紀錄），再重新做 host 保護探針與 check，才啟動命令。結束後核對範圍、授權及 hook 拒絕紀錄，移除 active lease；錯誤／逾時退出 2。

控制檔案受到唯讀檔案系統保護時，OS 可能回報 `EROFS`（唯讀檔案系統），而非一般的權限拒絕；兩者都算該次寫入被拒絕。其他 I/O 錯誤仍讓整個探針失敗，不當成保護成功。worker 目錄自己不可寫時也不能放行，不能只因所有地方都寫不進去就宣稱隔離配置正確。

每份收據寫入或原子替換後、取得／更新 lease 後都立即重驗實際新檔案；新檔漏保護時拒絕並移除未驗證收據或 lease，須由操作者補好配置後重新產生，不回退使用舊核准。追加 audit 後也重驗；失敗時保留該診斷檔、拒絕這次操作，不把失敗掩成成功。`hook` 同樣包含重新探測，不能只靠過往的 `verified` 字樣。

圖、政策、任務或受保護執行程式的內容或檔案權限改變，舊收據失效。實作中的正常 scope 內改動不會讓同一個 active lease 每改一行就重問；關卡收據只代表**開工當下**來源，不能冒稱施工後品質仍通過。重開下一段工作前須對當前來源重新 attest。

## #109 v2 失敗修復入口

來源 repo 的 `docs/task-runner.md` 與 `docs/task-runner/example-v2.json` 定義完整閉環。這是操作者明示選用的 v2 契約；既有 v1 `check`／`run` 仍要求所需政策關卡全過。runner 不代表核准人，也不自行安裝 hook 或修改 host 權限。

v2 registered task 要把 `acceptance`、`artifacts`、`workflow` 與 plan 寫成同一內容。`workflow` 固定三個依序的 guard／clean／harden 檢查和一個 verify 驗收，各有 preflight 與 command argv；`repairs` 明列可修復的失敗名稱、精確命令與最多次數。命令使用已受保護的執行檔；外部適配腳本列入 `trusted_files`。工具回報須有相符的四態／退出碼，實際檢查的檔案證據會被封存；verify 還須逐項對應 `acceptance`。

操作者在看過圖、scope、命令與次數後，以 `approve-repairs <控制參數> --by <核准人>` 建立一次預授權。runner 在每輪施工後呼叫 `assess --round N`；只在當前來源有可修復的實測「失敗」時，controller 才能依序呼叫 `prepare-repair --round N`、`check-repair --round N`、`run-repair --round N -- <已登記精確命令>`。修復名額在 worker 啟動前標成已使用；中斷或結果不明時不能重播。失敗收據、修復結果與新驗收收據各自保留，修復不把一般 `check` 的紅燈改綠。

`preflight` 失敗、工具未執行／阻塞、輸出格式不符、驗收缺逐項檔案證據、source 漂移、保護不足、超過次數或授權版本改動都停止。人審七類風險、scope、抽樣拒絕、host 寫入保護與 active lease 在修復入口仍生效。這個預授權只涵蓋具體契約和次數，不是授權模型自行修改命令或規則。

自動等級輸出含核准依據與 `sampling: pending`。操作者抽樣後用 `review <控制參數> --by <審查人> --decision accepted` 或 `rejected` 登錄當前來源的結果；拒絕會阻止該來源再次開工。這個腳本不自行選樣或替人審查。

## hook 與中斷處理

[hook 範例](../assets/approval-hooks.json) 採同步 `PreToolUse`、matcher `*`。固定控制參數由可信設定提供，不能取模型輸入的政策或 store 路徑。`hook` 從 stdin 讀 Codex／Claude 的事件，重新核對 active lease、版本與 scope；未知工具拒絕。所有例外都退出 2，正常 CLI 的非零訊息不是唯一保護層。

工具回報 include `Bash`、`apply_patch`、`Write`／`Edit`／`Read` 與已知協調工具名稱；需新增別名時用真事件核對，不能把父程序無法建立子代理算成子代理受保護。MCP 等未知工具預設拒絕；本版未做全工具解析器。

**worker 退出 0 不等於獲准。** `run` 還會檢查 active lease、來源範圍與本次 hook deny 紀錄，抓到「工具被擋但 agent 正常回報結束」的情況。反之，沒有 hook 呼叫也不能當接線驗證成功：操作者要依原始工具事件、hook 呼叫及檔案結果驗證實際使用的 host 與子代理路徑。

中斷後先照 #82 核對工作樹與程序。若程序被強制終止，可能留下 `active.json`；先確認舊 worker 已停止，再由操作者清除該 task 的 active lease，不讓 worker 自行覆蓋。這裡沒有排程器、續跑引擎或自動清除使用者程序。

## 已驗證的原生接線與限制

2026-10-27 以 Codex 0.164.0 與 Claude Code 2.1.311 實跑非互動、互動及真子代理，缺核准、圖改版及超範圍工具呼叫皆拒絕；當前核准寫入成功。每套原生 Bash 對 12 個控制檔案的 open／chmod 共 24 次均由 OS 拒絕。詳細版本、設定、工具事件與失敗重驗見來源 repo 的 `evals/results/issue-105-native-gate-2026-10-27/`。這是部署範例的驗收，不代表安裝技能後自動配置完成。

Codex 使用正式 permissions profile 並正常審查 hook 信任；Claude 使用明示 settings、嚴格 Bash sandbox 與 `onFailure: block`。Claude 的非 Bash 工具仍走原生權限層，不能由 Bash sandbox 直接推定保障。一般使用者設定不是不可關閉的受管設定；部署時仍須依 [Codex hooks](https://learn.chatgpt.com/docs/hooks)、[Codex permissions](https://learn.chatgpt.com/docs/permissions)、[Claude hooks](https://code.claude.com/docs/en/hooks) 與 [Claude sandboxing](https://code.claude.com/docs/en/sandboxing) 核對實際版本、timeout 與失敗處理。

## 不能省略的風險說明

- 這個 Python 腳本不是 sandbox。收據防偽依賴 host 保護，且操作者須如實列出所有權限設定與可信 launcher。探針是特定時間點與操作的證據，不能證明未知平台、動態受管政策或後續設定變更仍安全；放行與寫入後會重驗，執行中控制設定仍要維持不變。多次探針會累加時間；單次 launcher timeout 不是整個 hook 的總耗時上限，部署者須核對 host 的 hook timeout 與失敗處理。
- 同步 hook 本身可能跑在 worker sandbox 外。它與 Python、launcher、控制設定都必須受保護；只有收據外移不夠。
- 一般使用者設定可關閉 hook 的環境，不能宣稱不可關閉；需受管設定才能作該保證。host timeout／程序崩潰可能有自己的預設處理，不能把「腳本會 exit 2」推成所有 host 錯誤都會擋下。
- 精確登記的 shell 程式仍能做很多事；不解析完整 shell，也不把命令清單當成細粒度 filesystem 強制。host 必須限制寫入，scope 偏離另在每次檢查與工作結束擋下。服務、資料庫、外部通知等副作用要另外在任務與 host 權限內處理。
- 命令 timeout 不保證作業系統已終止所有後代程序；host 必須管理程序生命週期，中斷後仍依 #82 核對。單次命令的 timeout 不是整批工作的 token／成本預算。完整 runner、認證服務、排程與容量保證留給其他工作，不在這裡暗中建立。

## runner 完成後的交付包

任務 `completed` 後，可用 [交付包](../assets/delivery_pack.py) 在本地產出 `pr-body.md` 與 `delivery.json`（輸入是 runner 印出的 JSON、runner plan 與最新 assessment）。只寫檔，不 `git push`、不開 PR、不合併；票只用一般引用，本文不含關票關鍵字。任務不是 `completed`（失敗、`needs_review`、`paused`、`waiting_repair`）時只產出標示「未完成」的 `delivery-status.md`，不產出 PR 本文。之後 head 又有新 commit，用 `check` 子命令會標「過期」。
