# AGENTS.md — AI_IT_Go 開發與環境規範

本檔給 Antigravity（agy）與 Grok 讀，是本 repo 的入口。回覆與文件一律使用**繁體中文**；代號、欄位名、指令保留英文。

本專案以 `.agents/` 為唯一真實來源（Single Source of Truth）：規則正本在 `.agents/rules/*.md`，技能在 `.agents/skills/`。agy 讀 `.agents/rules` 與 `.cursor/rules/*.mdc`；Grok Build 讀本檔與 `.cursor/rules/*.mdc`。`.cursor/rules/*.mdc` 由腳本從 `.agents/rules/` 產生，不要手改。

- **GCP 永久免費額度規範**：@[.cursor/rules/gcp-free-tier.mdc](.cursor/rules/gcp-free-tier.mdc)
- **系統層級 CLI 工具規範**：@[.cursor/rules/system-cli-tools.mdc](.cursor/rules/system-cli-tools.mdc)
- **Python 環境與套件同步規範**：@[.cursor/rules/python-environment.mdc](.cursor/rules/python-environment.mdc)
- **Git 結構化提交流程規範**：@[.cursor/rules/git-commit-workflow.mdc](.cursor/rules/git-commit-workflow.mdc)
- **知識庫（knowledge/）作業規範**：@[.cursor/rules/knowledge-base.mdc](.cursor/rules/knowledge-base.mdc)
- **專案提示、開 PR 與 issue 附圖規範**：@[.cursor/rules/project-workflow.mdc](.cursor/rules/project-workflow.mdc)
- **跨專案通用學習筆記技能**：@[.agents/skills/study-notes/SKILL.md](.agents/skills/study-notes/SKILL.md)
- **測試與交接技能（移植到 Investment_Tracker）**：[.agents/skills/trial-handoff/SKILL.md](.agents/skills/trial-handoff/SKILL.md)

規則正本（改完後執行 `python scripts/write_cursor_rules.py --write` 重產 `.cursor/rules/*.mdc`）：

- `.agents/rules/gcp-free-tier.md`
- `.agents/rules/system-cli-tools.md`
- `.agents/rules/python-environment.md`
- `.agents/rules/git-commit-workflow.md`
- `.agents/rules/knowledge-base.md`
- `.agents/rules/project-workflow.md`

## 開發、擴充與提交鐵律

1. **擴充規則與技能**：新增任何規則或技能時，建立於 `.agents/rules/<rule-name>.md` 或 `.agents/skills/<skill-name>/`，並同步更新本檔的引用清單與「規則摘要」。規則變更後執行 `python scripts/write_cursor_rules.py --write` 重產 `.cursor/rules/*.mdc`（`committer.py` 會檢查）。
2. **測試通過主動使用技能自動 Commit**：任何變更必須先通過 `pytest` 與 `ruff check .` 驗證無誤；完成後 Agent 必須主動使用 `.agents/skills/commit-workflow/scripts/committer.py` 執行結構化 Commit 與 Push，嚴禁使用未經驗證的手動提交，無需等待使用者口令。
3. **分支與 PR 鐵律**：所有變更一律在指定的分支上進行並向 `main` 發起 Pull Request，禁止直接 push 到 `main` 分支；GitHub Actions CI 全綠後採 Merge Commit 合併。分支用 `agy/<task-name>`、`grok/<task-name>`；這兩個前綴的 PR 在 `lint-and-tests` 通過後由 CI 自動合併。

## 必守重點

1. 變更先通過 `pytest` 與 `ruff check .`，再用 `.agents/skills/commit-workflow/scripts/committer.py` 提交與推送。
2. 一律在分支上開 PR 向 `main`，禁止直接 push `main`；CI 全綠後採 Merge Commit（`agy/*`、`grok/*` 由 CI 自動合併）。
3. 新增規則或技能時，更新本檔的引用清單，並補上對應 `.cursor/rules/*.mdc` 引用與「規則摘要」一行；改完 `.agents/rules/` 後執行 `python scripts/write_cursor_rules.py --write` 重產 `.cursor/rules/*.mdc`（`committer.py` 會檢查）。
4. 嚴禁將金鑰、webhook 網址、個人資訊寫入 git。
5. Jira（HAC）只記「新知識擴展」與「新工具加入」（工具歸 Epic HAC-16）；一般任務由 PR、CI 與 GitHub issue 追蹤，不另開卡。
6. Google Drive 資料夾或檔案名稱含 `#No permission, no open.` 者（以及這類資料夾內的全部內容）一律不開啟、不讀取、不預覽、不列入、不掃描，即使唯讀也不行，除非 Hachi 明確允許該項目。名稱含 `no open` 的資料夾同樣不進入。

## 規則摘要（`.cursor/rules/`）

- [gcp-free-tier.mdc](.cursor/rules/gcp-free-tier.mdc)：GCP 一律走永久免費額度，區域預設 `us-central1`，Cloud Run／Functions 設 `--max-instances=1`，付費服務先告知再執行。
- [system-cli-tools.mdc](.cursor/rules/system-cli-tools.mdc)：系統層級 CLI 工具清單、路徑與安裝指令（`gcloud`、`gh`、`uv`、`rg`、`fd` 等）。
- [python-environment.mdc](.cursor/rules/python-environment.mdc)：以 `pyproject.toml` 為唯一依賴來源，新增套件須同步更新該規則檔內的 toml 區塊。
- [git-commit-workflow.mdc](.cursor/rules/git-commit-workflow.mdc)：提交一律用 `committer.py --message-file`，不手動 `git commit -m`；PR 經 CI 全綠後以 Merge Commit 合併。
- [project-workflow.mdc](.cursor/rules/project-workflow.mdc)：新 session 先跑 `committer.py --sync` 並處理公告欄（`board-todo`）到期待辦；Drive 不開啟名稱含 `#No permission, no open.` 的資料夾或檔案，也不進入標記「no open」的資料夾；PR 先開草稿並設 assignee；`agy/*`、`grok/*` 的 PR 在 CI 通過後自動合併，測試用 PR 不用這兩個前綴；問題截圖存 Drive `tmp/screenshot` 後在 issue 貼連結，不 commit 圖片。
- [knowledge-base.mdc](.cursor/rules/knowledge-base.mdc)：`knowledge/wiki/` 頁面需 front matter 與逐字引用，修改後跑 `python scripts/knowledge_lint.py`；`knowledge/raw/` 只放無敏感資訊的來源，改既有檔須先經 hachi 同意。
