# AI_IT_Go — AI IT 的修練場

這個 repo 是練習 AI 與 IT 實務的修練場：實驗工具、驗證做法、累積可重複使用的技能（skills）與筆記。

## 目前內容

| 路徑 | 說明 |
| :--- | :--- |
| `.claude/rules/` | 唯一真實來源之模組化規則庫（含 GCP 免費額度、CLI 工具、Python 依賴同步、提交流程規範） |
| `.cursor/rules/` | Grok Build 與 agy 讀取的規則全文；由腳本從 `.claude/rules/` 產生，不要手改 |
| `.claude/skills/commit-workflow/` | 結構化 Git 提交流程 skill，含 `committer.py`（附敏感檔、依賴與規則索引同步檢查）與測試 |
| `AGENTS.md` | Antigravity 轉接入口。agy 讀 `.cursor/rules/*.mdc`（由 `.claude/rules` 產生，不要手改）；並提醒先測試後提交 |
| `CLAUDE.md` | Claude 專案規範入口索引（自動引用 `.claude/rules/`） |
| `knowledge/wiki/agy-session.md` | Slack、GCP 與 GitHub 環境與監控完整配置指南 |
| `knowledge/wiki/google-news-antigravity.md` | Google 新聞 RSS × NotebookLM 零費用自動化指南與 Runbook |
| `pyproject.toml` | Python 3.14 單一依賴來源與工具配置（與 `.claude/rules/python-environment.md` 同步） |
| `scripts/init.sh` | 專案環境自動初始化腳本（GCP 認證與 `.venv` 建置） |

## 使用方式

### 提交流程

```bash
# 暫存並印出 diff 與模板，供草擬 Commit Message
python .claude/skills/commit-workflow/scripts/committer.py

# 提交已草擬好的訊息並推送
python .claude/skills/commit-workflow/scripts/committer.py --message-file .git/COMMIT_MSG_TEMP --no-stage

# 小型變更：自動產生精簡訊息並提交
python .claude/skills/commit-workflow/scripts/committer.py --auto-quick
```

參數與規範見 [`SKILL.md`](.claude/skills/commit-workflow/SKILL.md)。

### 執行測試

```bash
pip install pytest
python -m pytest .claude/skills/commit-workflow/scripts/tests
```

### 新聞自動化（已搬移）

每日新聞日報與 Google News 抓取工具已於 2026-12-14 搬到 `Investment_Tracker` 的 `.claude/skills/daily-news-notebook/`，本 repo 不再保留程式。原理與臨時主題查詢見 [google-news-antigravity.md](knowledge/wiki/google-news-antigravity.md)。
