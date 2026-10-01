# 關卡接線

本入口自己不能安裝 hook，也不能替使用者改 CI。沒有接線時，門檻只是指令層的約定；接上之後才由工具強制。接線是一次性的授權變更，與被檢查的程式分開提出。

## 步驟

1. 取得寫入目標 repo 的授權，把 [mutation_gate.py](mutation_gate.py) 複製到目標 repo（慣例位置：`tools/gates/mutation_gate.py`）。ZIP 內的檔案不帶執行權限，用 `python3 tools/gates/mutation_gate.py` 呼叫。技能目錄內的 references 用 `assets/mutation_gate.py` 示範同一支腳本，複製後改用目標 repo 的路徑。
2. 在目標 repo 記錄生效門檻與範圍，讓每次輸出可以對照。
3. 接上 CI（突變測試成本高，一般不掛在每次編輯後），確認退出碼 2 會真的擋下流程。
4. 之後改門檻、範圍或忽略清單都要單獨回報理由，不與被檢查的變更混在一起。

## 指令

```sh
mutmut run && mutmut export-cicd-stats && mutmut results > mutation-results.txt && python3 tools/gates/mutation_gate.py --report mutation-results.txt --format mutmut-results --totals mutants/mutmut-cicd-stats.json --ignore mutation-ignore.json
```

## Claude Code hook（settings.json）

```json
{
  "hooks": {
    "Stop": [
      {
        "hooks": [
          { "type": "command", "command": "mutmut run && mutmut export-cicd-stats && mutmut results > mutation-results.txt && python3 tools/gates/mutation_gate.py --report mutation-results.txt --format mutmut-results --totals mutants/mutmut-cicd-stats.json --ignore mutation-ignore.json >&2" }
        ]
      }
    ]
  }
}
```

結尾的 `>&2` 不能省略：Claude Code 只把退出碼 2 的 hook 之 **stderr** 回饋給模型，關卡的失敗明細印在 stdout，不轉向就只會被擋下而看不到原因。

用 `Stop` 而非 `PreToolUse`：關卡要看的是一次變更完成後的狀態，逐次工具呼叫攔截只會拖慢而擋不準。突變測試通常是分鐘到小時級，掛 Stop 幾乎一定不可接受；指令必須包含重跑引擎的步驟，只讀舊報表會讓過期結果永遠通關。

## CI

```yaml
- name: gate
  run: mutmut run && mutmut export-cicd-stats && mutmut results > mutation-results.txt && python3 tools/gates/mutation_gate.py --report mutation-results.txt --format mutmut-results --totals mutants/mutmut-cicd-stats.json --ignore mutation-ignore.json
```

CI 是唯一不能被本機設定繞過的一層；只有 hook 沒有 CI 時，要說明門檻在 CI 上尚未生效。
