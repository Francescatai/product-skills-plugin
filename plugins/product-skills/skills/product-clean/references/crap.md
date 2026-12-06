# CRAP 與重構順序

## 依據等級與公式

CRAP 由 Alberto Savoia 與 Bob Evans 提出，不是 Uncle Bob 發明。對單一函式：

```
CRAP(m) = C² × (1 − cov)³ + C
```

C 是圈複雜度，cov 在這個表示式中為 0–1；工具輸出百分比要先除以 100。精確公式、門檻 6／8、CC 30 這些數值，以及下面的 CRAPload 算式，都屬文獻補充與本套件的實作選擇，不是 Uncle Bob 的主張。訪談直接依據的部分是：AI 對雜亂程式碼的承受力有極限、每個任務完成後立刻清理不累積、品質價值不可妥協。

## 門檻的數學意含

cov = 1 時 CRAP = C，所以 **CRAP 永遠不小於 C**。門檻 6 等於「每個函式圈複雜度不得超過 6，且覆蓋接近完整」；門檻 8 同理。這代表：

- C > 門檻：補測試不可能達標，只能重構。關卡會直接標「重構優先」。
- C ≤ 門檻但 CRAP 超標：是覆蓋不足，先補能辨識錯誤行為的測試。
- C > 30：即使有測試也難以安全修改，先寫特徵測試保護行為，再拆分責任，不要直接改。

三次方懲罰讓「複雜度中等、覆蓋很低」的函式排在最前面，這也是補測試投資報酬最高的區段。

## 順序與工作量

依 CRAP 倒序處理。CRAPload 是本套件採用的可計算下限，用來估「至少還要做多少」：

```
CRAPload = Σ（超標函式的未覆蓋行數 + max(0, C − 門檻)）
```

它只是下限：重構通常會改變複雜度分布，實際工作量更高。用它排期，不用它承諾完成時間。

ratcheting：門檻可以先設在目前最差值附近，每次變更只准往下，不准回升。放寬門檻與收緊門檻都要記錄理由與適用範圍。

已經永久固定在某一側的條件開關，其死分支通常拉高圈複雜度卻不再有分支價值：清除死開關與死分支是重構手段之一，可能降低 CRAP，但不是公式或門檻的一部分，不單獨計分。仍在兩側之間切換的開關不是清除候選。

## 執行

腳本：[crap.py](../assets/crap.py)。它要兩樣東西：覆蓋率報表，以及每個函式的複雜度與行號範圍。兩者各有數種來源，公式與門檻判讀完全相同。

```sh
# Python：覆蓋率用 coverage.py 的 JSON，複雜度由腳本自己算
python3 -m coverage run -m pytest -q
python3 -m coverage json -o coverage.json
python3 assets/crap.py --coverage coverage.json --include src/ --max-crap 6 [--json]

# 其他語言：覆蓋率用該語言工具的 lcov，複雜度用 lizard
npx jest --coverage --coverageReporters=lcov
lizard --csv src > lizard.csv
python3 assets/crap.py --coverage coverage/lcov.info --coverage-format lcov \
  --complexity lizard.csv --complexity-format lizard-csv --include src/ --max-crap 6
```

| `--coverage-format` | 產生方式 |
|---|---|
| `coverage-json`（預設） | coverage.py 的 `coverage json` |
| `lcov` | lcov 是通行的覆蓋率交換格式，jest、c8、gcov、Go 的轉檔工具都輸出得了 |
| `cobertura` | Cobertura XML，JaCoCo（Java）、gcovr、coverage.py 的 `coverage xml` 都輸出得了。**解析器只讀 `class` 的 `filename`，不讀 `<sources>`**，所以 `filename` 必須已經是 `--root` 相對路徑；coverage.py 與 gcovr 預設把共同前綴放進 `<sources>`，要自己把它接回 `filename` 或改用 `lcov` |

| `--complexity-format` | 產生方式 |
|---|---|
| `python-ast`（預設） | 腳本自己算，只適用 Python，不需要 `--complexity` |
| `lizard-csv` | lizard 是支援二十餘種語言的複雜度量測工具：`lizard --csv src` |
| `functions` | `{"functions": [{"file", "function", "line", "end_line", "cc"}, ...]}`，給沒有現成解析器的工具轉接用 |

`python-ast` 不接受 `--complexity`，另外兩種一定要 `--complexity`；配錯時腳本以使用錯誤結束。本關卡不自己寫各語言的語法分析器，缺的語言靠轉成 `functions` 的形狀接進來。

TypeScript 與 JavaScript 有一支可選的轉接器 [ts_complexity.py](../assets/ts_complexity.py)：用 tree-sitter 算每個函式的複雜度，輸出 `functions` 格式，所以不必另外裝 lizard。它需要第三方套件 `tree-sitter` 與 `tree-sitter-language-pack`（文法第一次使用時可能要連網下載），在拋棄式環境安裝，不裝進專案；沒有裝或沒有任何函式被量到時它退出 3 並寫明原因，不是通過。計分規則照 crapper 的 TypeScript 規則（`??` 與 `?.` 各算一個決策點；頂層函式、類別方法、頂層 `const f = () => …` 各為一項；寫在函式裡的回呼與事件處理併入外層，所以內聯處理器很多的 React 元件會當成一個大函式計分）。語法有錯的檔案跳過並列出，crap.py 會把它們列為「沒有複雜度條目」。

**口徑要一致。** 專案已有自己的 TypeScript 複雜度工具時，優先用它，不要拿兩份分數互比：口徑不同分數就不同。最大的差異是巢狀函式。這支轉接器把它併入外層，專案自己的工具常把它記在巢狀函式自己頭上；同一份 travel-easy 前端，這支轉接器有 160 個函式的複雜度超過 6，而專案自己的 `crap.mjs`（用 TypeScript 編譯器、巢狀函式各自計分）在它的 check.sh 一直回報通過（我沒有重跑）。`crap.py` 的輸出會寫出 `complexity_caliber`，換工具或換口徑時要重新建立基準，不拿舊分數比。

```
python3 ts_complexity.py frontend/src --root . > complexity.json
python3 crap.py --coverage lcov.info --coverage-format lcov --complexity complexity.json --complexity-format functions --root .
```

覆蓋率與複雜度是兩份分開的報表，路徑寫法與行號都必須對得起來，否則函式對不到覆蓋率。腳本會把落在 `--root` 之內的絕對路徑轉成相對路徑，`./src/a.ts` 也正規化成 `src/a.ts`；其餘差異要自己弭平。**對不起來的三種情況都讓關卡失敗並逐項列出**，因為量不到不等於通過：

| 輸出 | 意思 | 處理 |
|---|---|---|
| `no coverage entry: <檔案>` | 有函式卻沒有覆蓋率資料 | 擴大覆蓋率報表的範圍，或用 `--include` 縮小關卡範圍 |
| `no complexity entry: <檔案>` | 有覆蓋率卻不在複雜度報表裡 | 擴大複雜度工具的掃描範圍，或用 `--include` 縮小關卡範圍 |
| `no coverage lines: <檔案>:<行> <函式>` | 函式的行號範圍內沒有任何覆蓋率資料 | 兩份報表要出自同一份原始碼的行號（轉譯後的行號對不上原始碼是常見原因） |

前兩項是對稱的：把檔案從覆蓋率報表裡拿掉不能等於把它從關卡裡拿掉，把複雜度工具的掃描範圍縮小也一樣。第三項只檢查有分支的函式（圈複雜度大於 1），因為沒有分支的宣告式函式可能本來就沒有可量測的行。`python-ast` 不會踩到前兩項：它的檔案清單直接來自覆蓋率報表。

結束碼 0 通過、2 超標／有檔案或函式量不到／範圍內沒有任何函式、1 使用或讀取錯誤。輸出含生效門檻、兩種來源格式與口徑、範圍、每個超標函式的 CRAP／複雜度／覆蓋率與建議手段，以及 `shape`（函式數、敘述行數、平均行數）與 CRAPload。

被 `# pragma: no cover` 之類規則排除、而且**從未執行過**的行，在這個關卡計為未覆蓋：排除註解不能用來換取覆蓋率。被排除但確實執行過的行只計一次、計為已覆蓋，所以加不加這個註解分數相同——排除註解在這個關卡既不能加分也不再倒扣。`--include` 拼錯或範圍內沒有函式時關卡失敗，不會回報通過。

覆蓋率口徑是敘述／行覆蓋率，不是原文談的 basis-path coverage；lcov 與 Cobertura 的分支資訊不納入計算。複雜度口徑：`python-ast` 的規則寫在腳本頂端，巢狀函式各自計算不計入外層；`lizard-csv` 用的是 lizard 的 CCN，與前者不保證逐一相等。換工具或換口徑時要明示差異，不假裝可直接比較。只有複雜度與覆蓋率來自同一版本、同一程式單位時才比較前後數字；關卡輸出固定列出這兩個口徑就是為了這件事。

## 反作弊

- 拆碎函式可以壓低單一函式的 CRAP，但會讓 `shape` 的函式數暴增、平均行數暴跌。關卡只呈現不判定，由人審查每次拆分是否有真實的責任邊界。
- 寫執行卻不斷言的測試可以拉高覆蓋率並壓低 CRAP。這正是漏斗下一關的責任：突變測試會讓這種測試現形，所以不要把 CRAP 通過當成測試有效的證明。
- 刪測試、縮小 `--include`、調高 `--max-crap`、加 `# pragma: no cover` 都會改變結論。這些是設定變更，要單獨提出並附理由，不與被檢查的程式在同一次變更修改。

即使完整覆蓋時分數等於 C，也不代表測試具有足夠斷言。記錄工具版本、排除條件、涵蓋範圍及前後樣本。

門檻由 [關卡接線](../assets/hook.md) 決定是否真的擋得住。

來源：[Savoia：This Code is CRAP](https://testing.googleblog.com/2011/02/this-code-is-crap.html)。
