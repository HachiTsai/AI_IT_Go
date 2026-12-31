# AGENTS.md — Antigravity / 通用 Agent 入口

本檔是轉接入口。agy 讀 `.cursor/rules/*.mdc`（由 `.claude/rules` 產生，不要手改）。技能仍在 `.claude/skills/`。下列重點與規則摘要已內嵌於此，不讀其他檔案也能掌握全貌；細節與最新內容以各規則檔為準。Grok Build 讀 `.cursor/rules/`，由腳本從 `.claude/rules/` 產生，不要手改。

- **GCP 永久免費額度規範**：@[.cursor/rules/gcp-free-tier.mdc](.cursor/rules/gcp-free-tier.mdc)
- **系統層級 CLI 工具規範**：@[.cursor/rules/system-cli-tools.mdc](.cursor/rules/system-cli-tools.mdc)
- **Python 環境與套件同步規範**：@[.cursor/rules/python-environment.mdc](.cursor/rules/python-environment.mdc)
- **Git 結構化提交流程規範**：@[.cursor/rules/git-commit-workflow.mdc](.cursor/rules/git-commit-workflow.mdc)
- **知識庫（knowledge/）作業規範**：@[.cursor/rules/knowledge-base.mdc](.cursor/rules/knowledge-base.mdc)
- **專案提示、開 PR 與 issue 附圖規範**：@[.cursor/rules/project-workflow.mdc](.cursor/rules/project-workflow.mdc)

## 必守重點

1. 變更先通過 `pytest` 與 `ruff check .`，再用 `.claude/skills/commit-workflow/scripts/committer.py` 提交與推送。
2. 一律在分支上開 PR 向 `main`，禁止直接 push `main`；CI 全綠後採 Merge Commit（`claude/*`、`agy/*`、`grok/*` 由 CI 自動合併）。
3. 新增規則或技能時，更新 `CLAUDE.md` 的引用清單，並在本檔補上對應 `.cursor/rules/*.mdc` 引用與「規則摘要」一行；改完 `.claude/rules/` 後執行 `python scripts/write_cursor_rules.py --write` 重產 `.cursor/rules/*.mdc`（`committer.py` 會檢查）。
4. 嚴禁將金鑰、webhook 網址、個人資訊寫入 git。
5. Jira（HAC）只記「新知識擴展」與「新工具加入」（工具歸 Epic HAC-16）；一般任務由 PR、CI 與 GitHub issue 追蹤，不另開卡。

## 規則摘要（`.cursor/rules/`）

- [gcp-free-tier.mdc](.cursor/rules/gcp-free-tier.mdc)：GCP 一律走永久免費額度，區域預設 `us-central1`，Cloud Run／Functions 設 `--max-instances=1`，付費服務先告知再執行。
- [system-cli-tools.mdc](.cursor/rules/system-cli-tools.mdc)：系統層級 CLI 工具清單、路徑與安裝指令（`gcloud`、`gh`、`uv`、`rg`、`fd` 等）。
- [python-environment.mdc](.cursor/rules/python-environment.mdc)：以 `pyproject.toml` 為唯一依賴來源，新增套件須同步更新該規則檔內的 toml 區塊。
- [git-commit-workflow.mdc](.cursor/rules/git-commit-workflow.mdc)：提交一律用 `committer.py --message-file`，不手動 `git commit -m`；PR 經 CI 全綠後以 Merge Commit 合併。
- [project-workflow.mdc](.cursor/rules/project-workflow.mdc)：新 session 先跑 `committer.py --sync` 並處理公告欄（`board-todo`）到期待辦；Drive 輪詢不進標記「no open」的資料夾；PR 先開草稿並設 assignee；`claude/*`、`agy/*`、`grok/*` 的 PR 在 CI 通過後自動合併，測試用 PR 不用這三個前綴；問題截圖存 Drive `tmp/screenshot` 後在 issue 貼連結，不 commit 圖片。
- [knowledge-base.mdc](.cursor/rules/knowledge-base.mdc)：`knowledge/wiki/` 頁面需 front matter 與逐字引用，修改後跑 `python scripts/knowledge_lint.py`；`knowledge/raw/` 只放無敏感資訊的來源，改既有檔須先經 hachi 同意。
