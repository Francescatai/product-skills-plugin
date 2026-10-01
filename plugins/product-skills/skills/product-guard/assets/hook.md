# 關卡接線

本入口自己不能安裝 hook，也不能替使用者改 CI。沒有接線時，門檻只是指令層的約定；接上之後才由工具強制。接線是一次性的授權變更，與被檢查的程式分開提出。

## 步驟

1. 取得寫入目標 repo 的授權，把 [boundaries.py](boundaries.py) 複製到目標 repo（慣例位置：`tools/gates/boundaries.py`）。ZIP 內的檔案不帶執行權限，用 `python3 tools/gates/boundaries.py` 呼叫。技能目錄內的 references 用 `assets/boundaries.py` 示範同一支腳本，複製後改用目標 repo 的路徑。
2. 在目標 repo 記錄生效門檻與範圍，讓每次輸出可以對照。
3. 接上 本機 hook 與 CI，確認退出碼 2 會真的擋下流程。
4. 之後改門檻、範圍或忽略清單都要單獨回報理由，不與被檢查的變更混在一起。

## 指令

```sh
python3 tools/gates/boundaries.py --rules architecture-rules.json --root .
```

非 Python 專案改成先產生相依圖再讀報表，例如 `depcruise --output-type json src > depcruise.json` 之後加上 `--format dependency-cruiser --report depcruise.json`；可用的來源見 [相依方向與修復](../references/boundaries.md)。下面的 hook 與 CI 片段換掉指令即可，其餘不變。

## Claude Code hook（settings.json）

```json
{
  "hooks": {
    "Stop": [
      {
        "hooks": [
          { "type": "command", "command": "python3 tools/gates/boundaries.py --rules architecture-rules.json --root . >&2" }
        ]
      }
    ]
  }
}
```

結尾的 `>&2` 不能省略：Claude Code 只把退出碼 2 的 hook 之 **stderr** 回饋給模型，關卡的失敗明細印在 stdout，不轉向就只會被擋下而看不到原因。

用 `Stop` 而非 `PreToolUse`：關卡要看的是一次變更完成後的狀態，逐次工具呼叫攔截只會拖慢而擋不準。這一關很快，掛在每次變更後的成本可以接受。

## CI

```yaml
- name: gate
  run: python3 tools/gates/boundaries.py --rules architecture-rules.json --root .
```

CI 是唯一不能被本機設定繞過的一層；只有 hook 沒有 CI 時，要說明門檻在 CI 上尚未生效。
