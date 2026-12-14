---
name: daily-news-notebook
description: 每日台美六分桶新聞自動化工作流：以 google_news_digest.py 抓取頭條／政策／總經／產業／前瞻／AI資料中心六桶新聞，合併去重後透過 gemini-notebook MCP 匯入當天 NotebookLM 筆記本，並在 Issue #41 回報執行結果。
whenToUse: 排程（本機 Antigravity sidecar.json 每日 08:30 台北時間）觸發，或使用者在對話中說「跑今天的新聞日報」「補跑新聞筆記本」「執行 daily-news-notebook」時調用。
disableModelInvocation: false
metadata:
  version: "2026.12.09"
---

# Daily News Notebook Skill（每日台美六分桶新聞 → NotebookLM）

本技能是每日新聞自動化流程的唯一 SOP 來源。本機 `sidecar.json` 只負責排程與權限白名單，工作流內容一律以本檔為準，修改須經分支與 PR。

背景與設計脈絡：[`knowledge/wiki/google-news-antigravity.md`](../../../knowledge/wiki/google-news-antigravity.md)、Issue #40、#41、#45。

## 目標

每日建立一本 `YYYY-MM-DD_新聞日報` 筆記本，收錄 **50 則以上唯一新聞**（依 `resolved_url` 去重），涵蓋台灣（TW）與美國（US）六個分桶。

## 前置條件

- 在 repo 根目錄執行（指令使用相對路徑 `scripts/google_news_digest.py`）。
- 可用 `uv`；`gemini-notebook` MCP 已連線（需 `create_notebook`、`create_source`、`list_sources`、`list_notebooks`）。
- 可用 `gh` 並有權在 `HachiTsai/AI_IT_Go` 留言（回報 Issue #41）。

## 推薦執行方式：Graph Workflow（`run_workflow`）

本技能已提供 Graph Engineering 版本的動態工作流腳本，將 7 道抓取、合併去重、分批並行匯入、驗收重試與 Issue #41 回報拆為確定性程式節點與輕量 `flash_lite` 匯入節點，大幅減少上下文膨脹與執行時間：

- **確定性核心模組**：`scripts/daily_news_graph_lib.py`
- **Workflow 入口腳本**：`.claude/skills/daily-news-notebook/scripts/daily_news_workflow.py`

在 Antigravity 對話中可直接呼叫 `run_workflow` 執行：

- **正式執行**：`ScriptPath` 指向 `<repo>/.claude/skills/daily-news-notebook/scripts/daily_news_workflow.py`（`Args: {}`）
- **乾跑驗證（不建本、不匯入、不留言）**：`Args: {"dry_run": true, "bucket_limit": 2}`
- **補跑前一天**：`Args: {"backfill_note": "補跑 YYYY-MM-DD"}`

> 若執行環境不支援 `run_workflow`（例如純手動排程或降級模式），請直接依下方步驟 1～6 執行。

## 步驟 1：抓取分桶 JSON（10 道指令，合計配額 64 則）

所有指令皆帶 `--prefer-text --max-chars 6000 -f json`：本機先抽正文，抽不到足夠正文者淘汰並自動遞補。

| 分桶 | 地區 | 指令 |
| :--- | :--- | :--- |
| 桶1 頭條 | TW,US | `uv run python scripts/google_news_digest.py -r TW,US --hours 24 -n 4 --prefer-text --max-chars 6000 -f json` |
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

## 步驟 3：建立筆記本

使用 JSON 中的 `notebook_title`（`YYYY-MM-DD_新聞日報`，取執行當天日期）呼叫 `gemini-notebook` 的 `create_notebook`。

## 步驟 4：逐筆匯入來源（`create_source`）

- `delivery == "text"` 且 `excerpt` 非空：以 `textContent`（`mimeType: "text/plain"`）送出。
  - `displayName` 加分桶與地區前綴，例如 `[政策-TW] 標題 - 來源`（前綴用 `頭條`／`政策`／`總經`／`產業`）。
  - 內文開頭固定附上出處標頭：

    ```text
    標題：{title}
    媒體：{source}
    地區：{region}
    時間：{published_at}
    來源網址：{resolved_url}

    {excerpt}
    ```

- `delivery == "url"` 且 `resolve_ok == true`：以 `webContent.url = resolved_url` 送出。
- 其他情況不送出（還原或抽取失敗的文章已留在 `errors`）。

## 步驟 5：檢查最終狀態與入庫驗收

1. 呼叫 `gemini-notebook` 的 `list_sources`（帶 `pageSize: 100`，有 `nextPageToken` 時翻頁），統計 `ACTIVE`、`FAILED` 與 `PROCESSING` 數量（若仍有 `PROCESSING`，稍候重查一次）。
2. **實際入庫確認**：呼叫 `gemini-notebook` 的 `list_notebooks`（帶 `pageSize: 20`），確認回傳清單中確實存在本次建立的 `notebooks/<id>` 且 `displayName` 為當天的 `YYYY-MM-DD_新聞日報`，並確認 `ACTIVE > 0`（同時標註是否達 50 則目標）。
3. **部分入庫判定**：若送出筆數中未出現在 `list_sources` 的比例超過 10%，標題改為「⚠️ 部分入庫」並列出缺漏清單，不得標示為「✅ 入庫完成」。
4. **驗收失敗判定**：若步驟 3～4 失敗、`list_notebooks` 找不到當天筆記本、或 `ACTIVE == 0`，須在步驟 6（Issue #41 留言與對話摘要）開頭明確標示「❌ 未成功入庫」與失敗原因（如 OAuth 憑證失效或 MCP 連線錯誤），不得以正常完成回報。

## 步驟 6：回報 Issue #41（必做）

執行結束後，用 `gh issue comment 41 --repo HachiTsai/AI_IT_Go --body-file <檔案>` 留下一則當天回報，並在對話中輸出相同摘要。留言至少包含：

- 入庫驗收結果（是否於 `list_notebooks` 確認存在且 `ACTIVE > 0`；失敗時須明確標示「❌ 未成功入庫」與原因）
- 筆記本名稱、NotebookLM 連結、來源數（送出總筆數）
- `ACTIVE` / `FAILED` 數量
- errors 摘要：
  - 各分桶是否觸發大量 429
  - 是否有 Reuters 缺漏（說明實得筆數，以及 `errors` 是否出現 Reuters）
  - 失敗分桶或代表性錯誤前幾筆

**嚴禁**在留言中包含任何金鑰、webhook 網址或個人資訊（如 Email、帳號名稱）。

## 手動觸發與補跑

- 使用者在對話中要求時，可直接照本檔步驟 1～6 執行，不必等排程。
- `notebook_title` 一律取執行當天日期；補跑前一天時，請在 Issue #41 回報中註明「補跑」與原本應執行的日期。
- 官方 MCP 沒有刪除 API；重跑造成的重複筆記本需在 NotebookLM 網頁版手動清理。

## 本機排程（`sidecar.json`，不入 git）

`sidecar.json` 只保留：

- 排程：`CRON_TZ=Asia/Taipei 30 8 * * *`
- `restart_policy`: `"always"`
- `agent_permissions.access_grants`：
  - `command(uv run python <workspace>/scripts/google_news_digest.py)`
  - `command(gh issue comment)`
  - `mcp(gemini-notebook/create_notebook)`
  - `mcp(gemini-notebook/create_source)`
  - `mcp(gemini-notebook/list_sources)`
  - `mcp(gemini-notebook/list_notebooks)`

排程提示詞只需一句話指向本技能，例如：

```text
在 AI_IT_Go repo 根目錄，依 .claude/skills/daily-news-notebook/SKILL.md 執行今天的每日台美四分桶新聞流程（步驟 1～6），並在 Issue #41 回報。
```

## 變更紀錄

- **2026.12.13（續）**：依 `Investment_Tracker#640` 方案 B，將桶1 頭條（TW,US）由每區 8 則調降為 3 則（共 6 則），空出 10 則名額新增桶5 前瞻（TW 3 則 / US 4 則，72 小時）與桶6 AI資料中心（US 3 則，48 小時），維持總配額 64 則。
- **2026.12.13**：修復 Phase 4 批次匯入檔超過 `read_file` 46,080 bytes 上限導致的截斷漏送問題（改採每批最多 4 筆且 ≤ 32,000 bytes 緊湊 JSON 切分）；Phase 5 改以 `list_sources` 回傳的 `displayName` 清單做確定性對帳（預設僅回報漏入庫、不自動補送，避免誤判造成無法刪除的重複來源；需補送時可顯式傳 `auto_retry_missing: true`）；Issue #41 回報新增「總耗時」與漏入庫對帳資訊。
- **2026.12.09**：新增 Graph Workflow 模式（`scripts/daily_news_graph_lib.py` + `.claude/skills/daily-news-notebook/scripts/daily_news_workflow.py`），以並行抓取、確定性合併去重、分批隔離 `flash_lite` 匯入與自動重試驗收取代單一對話長迴圈。
- **2026.12.04**：步驟 5 新增 `list_notebooks` 實際入庫驗收與失敗判定規則，同步於本機 `sidecar.json` 補上 `list_notebooks` 權限。
- **2026.11.27**：自本機 `sidecar.json` 長提示詞抽離為專案 Skill（Issue #45），內容與原排程 SOP 一致，新增手動補跑說明。
