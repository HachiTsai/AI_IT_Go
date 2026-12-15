---
title: Google 新聞 → NotebookLM 自動化指南
sources:
  - knowledge/raw/google-news-notebook-architecture-2026-11-26.md
  - knowledge/raw/google-news-backfill-2026-11-26.md
  - knowledge/raw/daily-news-launchd-2026-12-14.md
updated: 2026-12-15
---

# Google 新聞 → NotebookLM 自動化指南

## 核心定位：零 API 費用的「RSS → NotebookLM」自動化情報流

> "腳本不再依賴 `GEMINI_API_KEY` 或 macOS Keychain，僅保留純抓取、還原與正文備援能力。" — knowledge/raw/google-news-notebook-architecture-2026-11-26.md

程式已於 2026-12-14 搬到 `Investment_Tracker` repo 的 `.claude/skills/daily-news-notebook/`，以下路徑都相對於該目錄。整個流程分成三層分工：

1. **`scripts/google_news_digest.py`（NT\$ 0）**：抓取多國 Google News RSS、地區內去重、還原原始媒體網址，並輸出 `{generated_at, notebook_title, articles, errors}` JSON。
2. **`scripts/daily_news_pipeline.py`**：由本機 `launchd` 每日執行，建當天筆記本（`YYYY-MM-DD_新聞日報`）、依 `delivery` 欄位送入來源、對帳並回報 `Investment_Tracker` 的 Issue #667，不經 AI 代理。
3. **NotebookLM**：免費接手摘要、跨國溫差比對、指定視角追問（投資人／工程師／資安／PM）與簡報轉換。

## 抓取與失敗保護設計

> "被擋網域清單（`BLOCKED_DOMAINS`）：`tw.stock.yahoo.com`、`cnbc.com`、`reuters.com` 實測會封鎖 NotebookLM 伺服器端抓取，命中時標記 `delivery="text"` 並僅對這些網域抽取正文 `excerpt`。" — knowledge/raw/google-news-notebook-architecture-2026-11-26.md

> "連結還原失敗處理：`resolve_google_news_url` 失敗時標記 `resolve_ok=false` 並記錄進 `errors`，不默默回傳 `news.google.com` 跳轉網址；若整批還原皆失敗則回傳非零結束碼。" — knowledge/raw/google-news-notebook-architecture-2026-11-26.md

> "`--prefer-text` 模式：本機先抽取所有文章正文改用 `textContent` 送進 NotebookLM，避開 NotebookLM 雲端爬蟲網域封鎖；本機仍遇 401/403 抽不到正文者則淘汰並遞補。" — knowledge/raw/google-news-backfill-2026-11-26.md

## 每日日報：為什麼不用 AI 代理搬資料

> "抓取、建本、匯入、對帳、回報沒有一步需要模型判斷。" — knowledge/raw/daily-news-launchd-2026-12-14.md

> "代理人抄錯資源 ID、自建第二本筆記本、漏判錯誤，且只讀了清單的一部分。" — knowledge/raw/daily-news-launchd-2026-12-14.md

> "CreateSource 每位使用者每分鐘上限 20 次，超過時 MCP 回 isError，不是 HTTP 429。" — knowledge/raw/daily-news-launchd-2026-12-14.md

執行方式、寫入規則與排程設定以 `Investment_Tracker` 的 `.claude/skills/daily-news-notebook/SKILL.md` 為準。

## 臨時主題查詢（非每日日報）

以下是在對話中臨時建主題筆記本的做法；每日日報不要用這個流程。

1. 在 `Investment_Tracker` 的 `.claude/skills/daily-news-notebook/` 目錄執行腳本取得 JSON（例：`uv run python scripts/google_news_digest.py -q "AI" -r TW,US --hours 24 -n 8 --prefer-text --max-chars 6000 -f json`；註：`--no-resolve` 僅供除錯略過還原用）。
2. 若腳本回傳非零結束碼、`articles` 為空或 `errors` 涵蓋全部地區，停止並通知使用者，不建立空筆記本。
3. 呼叫 `gemini-notebook` MCP 的 `create_notebook`，以 `notebook_title`（`YYYY-MM-DD_新聞日報`）建立當天筆記本。
4. 逐筆送入 `create_source`：
   - `delivery == "url"` 且 `resolve_ok == true`：送 `webContent.url = resolved_url`。
   - `delivery == "text"` 且 `excerpt` 非空：送 `textContent`（`mimeType: "text/plain"`），並在正文最前面固定加上出處標頭：
     ```text
     標題：{title}
     媒體：{source}
     地區：{region}
     時間：{published_at}
     來源網址：{resolved_url}

     {excerpt}
     ```
   - 還原或抽取失敗的文章會留在 `errors` 中，不會出現在 `articles`。
5. 呼叫 `list_sources` 檢查狀態。`create_source` 每分鐘上限 20 次；逾時或結果不明時先查清單再決定是否重送。
6. 回報使用者：筆記本名稱與連結、成功筆數、失敗筆數與標題（註：官方 MCP 無刪除 API，舊筆記本需於 NotebookLM 網頁版手動清理）。

返回 [[index]]。
