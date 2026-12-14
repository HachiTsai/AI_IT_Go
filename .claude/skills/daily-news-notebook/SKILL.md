---
name: daily-news-notebook
description: 每日台美六分桶新聞自動化工作流：以 google_news_digest.py 抓取頭條／政策／總經／產業／前瞻／AI資料中心六桶新聞，合併去重後由 scripts/daily_news_pipeline.py（不經 AI 代理）匯入當天 NotebookLM 筆記本，並在 Issue #41 回報執行結果。
whenToUse: 使用者在對話中說「跑今天的新聞日報」「補跑新聞筆記本」「執行 daily-news-notebook」時調用。
disableModelInvocation: false
metadata:
  version: "2026.12.14"
---

# Daily News Notebook Skill（每日台美六分桶新聞 → NotebookLM）

本技能是每日新聞自動化流程的唯一 SOP 來源。本機 `launchd` 每日 08:30 直接執行 `scripts/daily_news_pipeline.py`，不經任何 AI 代理；流程內容以本檔與該腳本為準，修改須經分支與 PR。

背景與設計脈絡：[`knowledge/wiki/google-news-antigravity.md`](../../../knowledge/wiki/google-news-antigravity.md)、Issue #40、#41、#45。

## 目標

每日建立一本 `YYYY-MM-DD_新聞日報` 筆記本，收錄 **50 則以上唯一新聞**（依 `resolved_url` 去重），涵蓋台灣（TW）與美國（US）六個分桶。

## 前置條件

- 在 repo 根目錄執行。
- 可用 `uv`；可用 `gh` 並有權在 `HachiTsai/AI_IT_Go` 留言（回報 Issue #41）。
- macOS Keychain 有 `GEMINI_NOTEBOOK_ADC_JSON`；環境變數 `GEMINI_NOTEBOOK_PROJECT_ID` 已設定（不設預設值，值不得寫入 repo）。

## 執行方式

排程由 `launchd` 執行。對話中要手動執行或補跑時，**只能**用同一支指令（專案 ID 取自本機排程設定檔）：

```bash
GEMINI_NOTEBOOK_PROJECT_ID="$(plutil -extract EnvironmentVariables.GEMINI_NOTEBOOK_PROJECT_ID raw \
  ~/Library/LaunchAgents/local.ai-it-go.daily-news.plist)" uv run python scripts/daily_news_pipeline.py
```

- 乾跑（不建本、不匯入、不留言）：加 `--dry-run`。
- 補跑：加 `--backfill-note "補跑 YYYY-MM-DD"`。
- **指令失敗就回報並停止**：不得改用 `gemini-notebook` MCP 手動匯入、不得自寫腳本、不得另建筆記本。官方 MCP 沒有刪除功能。
- `.claude/skills/daily-news-notebook/scripts/daily_news_workflow.py`（Antigravity `run_workflow`）自 2026-12-14 停用，不得執行。

## 步驟 1：抓取分桶 JSON（10 道指令，合計配額 64 則）

以下由 `daily_news_pipeline.py` 並行執行（定義在 `scripts/daily_news_graph_lib.py`），不需手動跑。

所有指令皆帶 `--prefer-text --max-chars 6000 -f json`：本機先抽正文，抽不到足夠正文者淘汰並自動遞補。

| 分桶 | 地區 | 指令 |
| :--- | :--- | :--- |
| 桶1 頭條 | TW,US | `uv run python scripts/google_news_digest.py -r TW,US --hours 24 -n 3 --prefer-text --max-chars 6000 -f json` |
| 桶2 政策 | TW | `uv run python scripts/google_news_digest.py -q '"央行" OR "金管會" OR "經濟部" OR "國發會" OR "關稅" OR "補貼" OR "新制"' -r TW --hours 48 -n 8 --prefer-text --max-chars 6000 -f json` |
| 桶2 政策 | US | `uv run python scripts/google_news_digest.py -q '"Fed" OR "Federal Reserve" OR "Treasury" OR "White House" OR "tariff" OR "SEC" OR "regulation"' -r US --hours 48 -n 8 --prefer-text --max-chars 6000 -f json` |
| 桶3 總經 | TW | `uv run python scripts/google_news_digest.py -q '"CPI" OR "GDP" OR "PMI" OR "景氣燈號" OR "出口" OR "通膨" OR "利率"' -r TW --hours 48 -n 8 --prefer-text --max-chars 6000 -f json` |
| 桶3 總經 | US | `uv run python scripts/google_news_digest.py -q '"CPI" OR "PCE" OR "GDP" OR "nonfarm payrolls" OR "unemployment" OR "inflation" OR "rate cut"' -r US --hours 48 -n 8 --prefer-text --max-chars 6000 -f json` |
| 桶4 產業 | TW | `uv run python scripts/google_news_digest.py -q '"AI" OR "半導體" OR "台積電" OR "法說會" OR "財報" OR "比特幣"' -r TW --hours 24 -n 8 --prefer-text --max-chars 6000 -f json` |
| 桶4 產業 | US | `uv run python scripts/google_news_digest.py -q '"AI" OR "semiconductor" OR "Nvidia" OR "earnings" OR "Bitcoin" OR "crypto"' -r US --hours 24 -n 8 --prefer-text --max-chars 6000 -f json` |
| 桶5 前瞻 | TW | `uv run python scripts/google_news_digest.py -q '"下週" AND ("台股" OR "美股") AND ("焦點" OR "行事曆" OR "大事")' -r TW --hours 72 -n 3 --prefer-text --max-chars 6000 -f json` |
| 桶5 前瞻 | US | `uv run python scripts/google_news_digest.py -q '"week ahead" AND ("stocks" OR "markets" OR "Fed")' -r US --hours 72 -n 4 --prefer-text --max-chars 6000 -f json` |
| 桶6 AI資料中心 | US | `uv run python scripts/google_news_digest.py -q '"data center" AND ("AI") AND ("power" OR "grid" OR "moratorium" OR "permit" OR "White House" OR "Congress")' -r US --hours 48 -n 3 --prefer-text --max-chars 6000 -f json` |

每道指令輸出 `{generated_at, notebook_title, articles, errors}`；每篇文章含 `region`、`title`、`source`、`published_at`、`resolved_url`、`resolve_ok`、`delivery`、`excerpt`。

## 步驟 2：合併、去重與失敗降級

1. 單一指令失敗（非零結束碼，或該桶 `articles` 為空）時：**略過該桶**，記下分桶名稱與 `errors` 前幾筆，其餘桶照常處理。
2. 依上表順序合併各桶 `articles`，以 `resolved_url` 去重，**保留第一筆**（避免跨桶重複）。頭條桶另依標題關鍵字（`HEADLINE_EXCLUDE_KEYWORDS`，娛樂／體育）略過無關新聞，計入「略過」筆數。
3. 只有在 **10 道指令全數失敗** 或 **合併後總數為 0** 時才停止：不建立空筆記本，將錯誤摘要留言到 Issue #41（格式見步驟 6）。

## 步驟 3～6：建本、匯入、驗收、回報（由腳本執行）

- 筆記本名稱 `YYYY-MM-DD_新聞日報`，每次執行只建一本。
- 匯入間隔固定，符合 `CreateSource` 每位使用者每分鐘 20 次的[官方配額](https://developers.google.com/notebook/docs/rate-limits)；超過配額時退避重試。
- 結果不明（逾時、5xx）先查 `list_sources`，確定沒寫入才補送一次；被拒絕的不重送。
- 驗收：`list_sources` 完整翻頁對帳，`list_notebooks` 確認筆記本存在。漏入庫超過 10% 標「⚠️ 部分入庫」；建本失敗、清單讀不到或 `ACTIVE == 0` 標「❌ 未成功入庫」。
- 回報留在 Issue #41。公開回報只放 HTTP 狀態與錯誤代碼；完整錯誤在本機 log。**嚴禁**包含金鑰、webhook 網址或個人資訊。
- 全量約 6 分鐘（62 筆實測）。重跑造成的重複筆記本需在 NotebookLM 網頁版手動刪除。

## 本機排程（`launchd`，不入 git）

`~/Library/LaunchAgents/local.ai-it-go.daily-news.plist`：

| 欄位 | 值 |
| :--- | :--- |
| `Label` | `local.ai-it-go.daily-news` |
| `StartCalendarInterval` | `Hour` 8、`Minute` 30（系統時區須為 Asia/Taipei） |
| `ProgramArguments` | `/opt/homebrew/bin/uv run python scripts/daily_news_pipeline.py` |
| `WorkingDirectory` | repo 根目錄 |
| `EnvironmentVariables` | `PATH`（含 `/opt/homebrew/bin`）、`GEMINI_NOTEBOOK_PROJECT_ID` |
| `StandardOutPath`／`StandardErrorPath` | `~/Library/Logs/ai-it-go/` 下的 `daily-news.out.log`／`daily-news.err.log`（plist 內寫絕對路徑） |

- 執行的是該工作目錄當下 checkout 的程式。
- 08:30 時 Mac 在睡眠會於喚醒後補跑；關機則當天略過。
- 停用：`launchctl bootout gui/$(id -u)/local.ai-it-go.daily-news`。
- 原 Antigravity sidecar `daily-tw-us-news-notebook` 已停用，不得同時啟用。

## 變更紀錄

- **2026.12.14**：改由 `launchd` 執行 `scripts/daily_news_pipeline.py`，不經 AI 代理；停用 Antigravity sidecar 與 `run_workflow` 版本；匯入加入配額節流。緣由見 Issue #41 2026-12-14 事件。
- **2026.12.13（續）**：依 `Investment_Tracker#640` 方案 B，將桶1 頭條（TW,US）由每區 8 則調降為 3 則（共 6 則），空出 10 則名額新增桶5 前瞻（TW 3 則 / US 4 則，72 小時）與桶6 AI資料中心（US 3 則，48 小時），維持總配額 64 則。
- **2026.12.13**：修復 Phase 4 批次匯入檔超過 `read_file` 46,080 bytes 上限導致的截斷漏送問題（改採每批最多 4 筆且 ≤ 32,000 bytes 緊湊 JSON 切分）；Phase 5 改以 `list_sources` 回傳的 `displayName` 清單做確定性對帳（預設僅回報漏入庫、不自動補送，避免誤判造成無法刪除的重複來源；需補送時可顯式傳 `auto_retry_missing: true`）；Issue #41 回報新增「總耗時」與漏入庫對帳資訊。
- **2026.12.09**：新增 Graph Workflow 模式（`scripts/daily_news_graph_lib.py` + `.claude/skills/daily-news-notebook/scripts/daily_news_workflow.py`），以並行抓取、確定性合併去重、分批隔離 `flash_lite` 匯入與自動重試驗收取代單一對話長迴圈。
- **2026.12.04**：步驟 5 新增 `list_notebooks` 實際入庫驗收與失敗判定規則，同步於本機 `sidecar.json` 補上 `list_notebooks` 權限。
- **2026.11.27**：自本機 `sidecar.json` 長提示詞抽離為專案 Skill（Issue #45），內容與原排程 SOP 一致，新增手動補跑說明。
