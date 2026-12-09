---- MODULE Skeleton ----
\* 範本：一個狀態機加一條不變量。改名稱、改狀態、改動作，並在每個動作旁寫它對應的 file:line。
\* 規則來源：<文件位置>。一個不可分割的步驟（一個交易、一次非交易的讀或寫、一次網路請求）在這裡就是一個動作。
EXTENDS Naturals
VARIABLES state, history        \* history：記下「做過 X」的布林，規則講到「做過之後」時用
Vars == <<state, history>>

States == {"idle", "busy", "done"}

Init == state = "idle" /\ history = FALSE

\* 對應程式碼 <路徑>:<行號>
Start == state = "idle" /\ state' = "busy" /\ UNCHANGED history
\* 對應程式碼 <路徑>:<行號>
Finish == state = "busy" /\ state' = "done" /\ history' = TRUE

Next == Start \/ Finish
Spec == Init /\ [][Next]_Vars

TypeOK == state \in States /\ history \in BOOLEAN
\* 不變量：任何時刻都成立的條件，要能對上文件的狀態表或契約。
Safe == state = "done" => history
====
