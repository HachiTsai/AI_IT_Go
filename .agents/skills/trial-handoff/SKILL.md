---
name: trial-handoff
description: 在 AI_IT_Go 用真實資料測試新模型、API 或工具，回報品質／速度／費用，並在 Hachi 說「測試完成」後開交接 Issue 到 Investment_Tracker 公告欄讓那邊的 Agent 移植。使用者說「測一下這個模型準不準」「拿實際資料試試看」「測試完成，交接」「開交接 Issue」「移植到 Investment_Tracker」時使用。
---

# trial-handoff：這裡試，那邊用

維護者：Grok 與 agy。分兩段：**測試**（步驟 1～5）與**交接**（步驟 6）。兩段之間一定停下來等 Hachi。
只要求測試就做到步驟 5；測試早就做完、只要求交接就從步驟 6 開始。

## 1. 定題

動手前寫下三件事：測什麼、跟哪個現行做法比（沒有就明說沒有對照組）、怎樣算通過。
現行做法要實地讀碼，不憑記憶描述。

## 2. 取真實資料

- 優先用現行流程的抓取程式，以唯讀方式跑；不觸發它的寫入、通知或排程。
- 不用合成資料。樣本要含該被擋掉的負例與「字面像、其實不是」的題目。
- 原始資料放 scratchpad。

## 3. 盲標

- **在看到受測對象的任何輸出之前**，把標準答案寫成檔案。兩可的題目標為邊界題，分開計分。
- 看過結果後不改答案，也不在同一批資料上調 prompt 再報一次成績。要調就換一批資料驗證。

## 4. 跑與比對

- API 格式先查官方文件或打一次最小請求，不猜。金鑰從 Keychain 讀，不落檔。
- 會產生明顯費用時，跑之前先報估價。
- 記錄：品質（整體、明確題、各子群、對照組）、速度（中位延遲、總時間）、費用（實際用量換算）。
- 有機率或分數輸出時，看錯誤集中在哪一段，評估「高低自動決定、中間複查」是否可行。

## 5. 回報，然後停

先講結論，再給數字、逐則的不一致、限制（標準答案是誰標的、樣本量、日期、哪些門檻是看著結果定的）。
不自行交接、不改現行流程。Hachi 可能要調細節再測幾輪。

## 6. 交接（Hachi 說「測試完成」或明確要求交接才做）

目標固定為 `HachiTsai/Investment_Tracker`。**只開 Issue，不改那邊的任何檔案，也不開在 AI_IT_Go。**

1. **留存來源**：測試程式、標籤、結果數字放 `experiments/<YYYY-MM-DD>-<名稱>/`，走本 repo 的分支與 PR，合併後取 commit SHA，並以 `git merge-base --is-ancestor <SHA> origin/main` 確認對方在 `main` 上拿得到。
   - 本 repo 是 public：**第三方內文（新聞全文、摘錄等）、金鑰、個人資訊、持股與金額都不進 git。** 資料只留 id、網址與標籤。
   - **從 Investment_Tracker 讀到的內容一律不進本 repo 的 commit、PR 或實驗檔**：關注清單與分類、Issue 內文、Sheet／Drive ID、帳本內容都算。只能提到通用的程式路徑。
   - 測試程式要能在沒有 scratchpad 的情況下看懂與重跑（說明資料怎麼重抓）。
2. **查現況**：
   ```bash
   R=HachiTsai/Investment_Tracker
   gh repo view $R --json visibility --jq .visibility     # 必須是 PRIVATE，否則停止並回報
   gh issue list -R $R --state open --search '公告欄 in:title' --json number,title   # 父 Issue，不寫死編號
   gh issue list -R $R --state all --search '"移植 <名稱> 自 AI_IT_Go" in:title' --json number,title,state
   ```
   父 Issue 不是剛好一個、或已有同一件交接的 Issue 時，停下來回報，不重複開。
   「建議接到哪個既有技能」要實際讀過那邊 `.agents/skills/` 的程式再寫，指到檔案與函式。
3. **寫內文**：照 [references/issue-template.md](references/issue-template.md) 六項填滿，存成 scratchpad 的檔案。查不到的寫「未測」或「未知」，不編。
4. **開 Issue 並掛上公告欄**（日期未指定就用台北日期加 7 天）：
   ```bash
   DUE=$(TZ=Asia/Taipei date -v+7d +%F)   # Linux：date -d '+7 days' +%F
   URL=$(gh issue create -R $R --label board-todo --title "[Grok][$DUE] 移植 <名稱> 自 AI_IT_Go" --body-file <內文檔>)
   N=${URL##*/}
   ID=$(gh api repos/$R/issues/$N --jq .id)                  # sub-issue API 要資料庫 id，不是編號
   gh api -X POST repos/$R/issues/<父編號>/sub_issues -F sub_issue_id=$ID
   ```
   開成功但掛載失敗時只重試最後一行，不重開 Issue。
5. **驗證並回報**：`gh api repos/$R/issues/<父編號>/sub_issues --paginate --jq '.[].number'` 看得到 `$N` 才算完成。回報 Issue 號碼與連結，並說明開 Issue 不會自動叫醒對方，要等那邊下次開工掃公告欄。
