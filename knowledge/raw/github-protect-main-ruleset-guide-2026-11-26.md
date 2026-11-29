# GitHub protect-main Ruleset 與 Auto-Merge 設定指南

來源：Confluence 頁面「GitHub protect-main Ruleset 與 Auto-Merge 設定指南」（2026-11-26）。

## 核心摘要

- 為確保 `main` 分支安全並實現「CI 全綠自動 Merge Commit ＋ 自動刪除遠端分支」，GitHub Repo 需同時具備三項設定：
  1. Repo 層級開啟 `allow_auto_merge` 與 `delete_branch_on_merge`。
  2. `main` 分支建立 Ruleset（`protect-main`），狀態設為 `Active`。
  3. Ruleset 中要求 `lint-and-tests` 狀態檢查通過，且不可勾選 `Require linear history`（以免阻擋 Merge Commit）。

## 背景與設定原理

- 為什麼光開 `allow_auto_merge` 不夠？
  - 若 `main` 沒有任何必須通過的 Status Check，GitHub 執行 `gh pr merge --auto` 時會認為條件已滿足而立即合併，不會等待 CI 完成。
- 為什麼不能勾選 `Require linear history`？
  - 本專案規範（`.claude/rules/git-commit-workflow.md`）要求 CI 全綠後採 Merge Commit 合併；`Require linear history` 會強制 Squash / Rebase，導致 Merge Commit 被拒。

## protect-main Ruleset 標準設定表

### 1. 基本設定與目標分支

| 欄位 | 設定值 | 說明 |
| --- | --- | --- |
| Ruleset Name | `protect-main` | 規則名稱 |
| Enforcement status | `Active` | 必須改為 Active 才會生效 |
| Bypass list | 留空 | 確保自己的 PR 也必須等 CI 通過 |
| Target branches | `Include default branch` | 套用至預設分支 `main` |

### 2. Branch rules 勾選項目

| 規則項目 | 是否勾選 | 原因 |
| --- | --- | --- |
| Restrict deletions | 勾選 | 防止誤刪 `main` 分支 |
| Block force pushes | 勾選 | 防止強推改寫 `main` 歷史 |
| Require a pull request before merging | 勾選（`Required approvals = 0`） | 強制所有變更走 PR，單人開發不卡關 |
| Require status checks to pass | 勾選（加入 `lint-and-tests`） | 必須等 GitHub Actions CI 全綠才能合併 |
| Require linear history | 不勾選 | 保留 Merge Commit 合併方式 |

## 日常搭配指令

```bash
# 開啟 Repo 自動合併與自動刪分支（一次性設定）
gh api -X PATCH repos/<OWNER>/<REPO> -F allow_auto_merge=true -F delete_branch_on_merge=true

# PR 轉為 Ready 後啟用自動 Merge Commit（CI 綠燈即自動合併並刪遠端分支）
gh pr ready <PR_NUMBER>
gh pr merge <PR_NUMBER> --auto --merge
```
