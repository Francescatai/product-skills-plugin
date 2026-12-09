# 工具鏈與同意流程

模型檢查器 TLC（TLA+ 的檢查器）與 Lean（定理證明工具）都跑在容器裡。原因有三個：不用改使用者的電腦，版本與雜湊固定，建好之後可以斷網執行。映像**不隨 skill 發出**，用到才建，而且依需要只建其中一個。

## 兩個映像

| 目標 | 用途 | 映像大小 | 建置時下載 |
|---|---|---|---|
| `tla` | 列舉交錯（絕大多數情況只需要它） | 約 350 MB | `tla2tools.jar` 4.5 MB、Java 執行環境基底映像、系統套件 |
| `lean` | 「對任意大小都成立」的證明 | 約 3.4 GB | Lean 4.36.0 工具鏈壓縮檔約 609 MB（解壓後約 3.4 GB）、基底映像、系統套件 |

要下載的檔案、來源網址、檔案大小與雜湊全部在 [formal-toolchain.json](../assets/formal-toolchain.json)，建置步驟在 [formal.dockerfile](../assets/formal.dockerfile)；兩份的版本與雜湊要一致。

## 流程

1. **先看有沒有。** 用 [formal_run.py](../assets/formal_run.py) 的 `tla` 或 `lean` 直接跑。映像沒建時它停下來、列出計畫、什麼都不下載（結束碼 3）。
2. **列計畫。** `formal_run.py plan tla`（或 `lean`）把要下載的內容、來源、大小、雜湊與映像名稱列出來。只要列舉交錯就只建議 `tla`；只有使用者要求「對任意大小成立」的證明時才另外建議 `lean`，並寫明大小。
3. **等使用者同意。** 沒有同意不建置，不替使用者決定。使用者拒絕時，回報「未執行」並說明少了什麼，不換成別的做法偷偷下載。
4. **建置。** 同意後才用 `formal_run.py build tla --yes-download`。沒有 `--yes-download` 一律拒絕（結束碼 6）。建置失敗就回報，不重試別的來源。
5. **離線執行。** 建好之後 `formal_run.py tla --root 專案目錄 --spec 模型.tla --cfg 模型.cfg`。容器用 `--network none`，專案以唯讀掛載，TLC 的工作檔寫在容器內，專案不會被改動。

## 前置條件不足時

- docker 不存在或 daemon（背景服務）沒啟動：回報**阻塞**，記下實際值，不自動安裝。
- 平台不是 arm64 或 amd64：Dockerfile 會明確失敗，回報未執行。
- 沒有網路而映像沒建：回報未執行；不要用主機上別的 Java 或 Lean 替代，因為版本與雜湊沒有保證。

## 已知限制

- 基底映像（`eclipse-temurin:21-jre`、`debian:bookworm-slim`）用標籤，沒有固定到摘要；系統套件由 apt 驗證簽章。雜湊保證的只有 `tla2tools.jar` 與 Lean 壓縮檔。
- 這份清單只在 arm64 建過；amd64 的 Lean 雜湊來自官方發行頁，沒有實際建過。
- 升級版本時，清單、Dockerfile 與映像標籤一起改，並重新跑 `tests/` 裡的清單一致性檢查與一次真實的建置。
