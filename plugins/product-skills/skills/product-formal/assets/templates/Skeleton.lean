-- 範本：狀態、動作、轉移函式，加一條「對任意長度的動作序列都成立」的定理。
-- 證明的是這個模型，不是真實程式碼；模型與程式碼的對應要另外寫明並用測試確認。
inductive St | idle | busy | done deriving DecidableEq, Repr
inductive Act | start | finish deriving DecidableEq, Repr

-- 對應程式碼 <路徑>:<行號>
def step : Act → St → St
  | .start, .idle => .busy
  | .finish, .busy => .done
  | _, s => s

def run : List Act → St → St
  | [], s => s
  | a :: as, s => run as (step a s)

/-- 規則：進入 done 之後，任何動作序列都不會離開 done。 -/
theorem done_stays (as : List Act) : run as .done = .done := by
  induction as with
  | nil => rfl
  | cons a as ih => cases a <;> simpa [run, step] using ih

-- 先看它會失敗：把下面這行取消註解，Lean 必須報錯；沒看過失敗的證明工具不能信。
-- theorem wrong : step .start .done = .busy := by rfl
