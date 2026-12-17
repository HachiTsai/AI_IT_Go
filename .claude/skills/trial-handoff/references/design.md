# trial-handoff 技能設計

2026-12-17，Hachi 核准。規模：小型（一份技能文件加一份範本，無程式）。

## 目的

AI_IT_Go 是試新工具、新模型的地方，Investment_Tracker 是實際使用的地方。
把「用真實資料測試 → 回報 → 交給那邊的 Claude 移植」做成固定流程，每次不必重講。

## 範圍

- 要做：`.claude/skills/trial-handoff/SKILL.md` 與 Issue 內文範本，並登記到 `CLAUDE.md` 的技能清單。
- 不做：通用測試框架、自動叫醒對方 Claude、直接修改 Investment_Tracker 的檔案。
- 不做：調整 2026-12-17 `gemini-decision-2` 測試的門檻與定義（技能完成後另外進行）。

## 流程

1. 定題：測什麼、跟哪個現行做法比、怎樣算通過。
2. 取真實資料，不用合成資料。
3. 盲標：答案先存檔，才跑受測對象。
4. 跑與比對：品質、速度、費用、錯誤、限制。
5. 回報後停下來，由 Hachi 看結果與調整，可多輪。
6. Hachi 說「測試完成」才交接：留存測試程式並取得 commit SHA，在 `HachiTsai/Investment_Tracker` 開子 Issue。

## 交接規格（Hachi 提供）

- 只開在 private 的 `HachiTsai/Investment_Tracker`，不開在 AI_IT_Go，不改對方檔案。
- 標籤 `board-todo`，掛在「公告欄」父 Issue 底下。
- 標題 `[Claude][完成日期] 移植 <名稱> 自 AI_IT_Go`，日期未指定就抓一週後。
- 內文六項：來源路徑與 commit SHA；測試結果（品質、速度、費用）；建議接到哪個既有技能；依賴、Keychain 服務名稱（不含值）、要連的網域；不要搬的暫時寫法；驗收標準。
- 開完回報 Issue 號碼。

## 限制

- AI_IT_Go 是 public：第三方內文（新聞全文等）不進 git，只 commit 測試程式、標籤與結果數字。
- 開 Issue 前確認目標 repo 仍是 private。
- 公告欄父 Issue 編號執行時查詢，不寫死。

## 做法取捨

| 做法 | 取捨 | 結果 |
| :--- | :--- | :--- |
| SKILL.md 加 Issue 範本 | 最小，步驟由 Agent 依題目調整 | 採用 |
| 加上通用測試框架程式 | 目前只有一個案例，抽象化多半猜錯 | 不採用 |
| 加上自動觸發對方 Claude | 多一套排程要維護，尚不知公告欄是否太慢 | 暫不做 |

## 驗收

調完 `gemini-decision-2` 測試細節後，用本技能做第一次真實交接；六項齊全、掛上公告欄、回報號碼即通過。
