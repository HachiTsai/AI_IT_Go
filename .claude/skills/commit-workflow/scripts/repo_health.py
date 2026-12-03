#!/usr/bin/env python3
"""committer 的 --sync / --patrol 輔助模組：安全拉取與環境巡檢。僅用標準函式庫（需 Python 3.11+）。

--sync    fetch 後只做 fast-forward；有未提交變更、分叉、已併入 main 的分支一律不動，只回報
--patrol  巡檢系統工具、git 狀態、Python 版本與 pyproject 宣告的套件是否已安裝
"""
from __future__ import annotations

import datetime as dt
import importlib.metadata
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

OK, WARN, FAIL = "OK", "WARN", "FAIL"
ICON = {OK: "✅", WARN: "⚠️ ", FAIL: "❌"}
# (名稱, 指令, 必要, 最低版本)
TOOLS = [
    ("git", ["git", "--version"], True, "2.30"),
    ("python3", ["python3", "--version"], True, "3.12"),
    ("uv", ["uv", "--version"], False, None),
    ("gh", ["gh", "--version"], False, None),
]


def _run(cmd, cwd=None, timeout=60):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)


def _vtuple(s: str):
    return tuple(int(x) for x in re.findall(r"\d+", s)[:3])


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _req_name(spec: str) -> str:
    return _norm(re.split(r"[<>=!~;\[ ]", spec.strip(), maxsplit=1)[0])


BOARD_LABEL = "board-todo"  # 公告欄待辦（公告欄父 Issue 的子 Issue）的標籤
_BOARD_TITLE = re.compile(r"^\[(Claude|agy|Hachi)\]\[(\d{4}-\d{2}-\d{2})\]\s*(.+)$")
_TAIPEI = dt.timezone(dt.timedelta(hours=8))


def _github_slug(repo: Path) -> str:
    """origin 是 github.com 才回傳 owner/repo；本機路徑或其他主機回傳空字串（不連網）。"""
    code, url = _run(["git", "remote", "get-url", "origin"], repo)
    m = re.search(r"github\.com[:/]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$", url.strip()) if code == 0 else None
    return f"{m.group(1)}/{m.group(2)}" if m else ""


def _gh_json(path: str, timeout: int = 10):
    """用 `gh api` 走 REST 讀取。讀不到回傳 None，不中止。"""
    code, out = _run(["gh", "api", path], timeout=timeout)
    if code != 0:
        return None
    try:
        return json.loads(out)
    except ValueError:
        return None


def _taipei_today(now=None) -> str:
    """雲端時區是 UTC，到期日一律以台北日期判斷。"""
    return (now or dt.datetime.now(dt.timezone.utc)).astimezone(_TAIPEI).date().isoformat()


def _board_rows(repo: Path, fetch=_gh_json, today: str = ""):
    """列出公告欄未關閉的待辦，依到期日排序。只讀。
    讀取失敗時明講，不回傳空清單，避免看起來像沒有待辦。"""
    slug = _github_slug(repo)
    if not slug:
        # 本機路徑（或沒有 origin）不需要公告欄；遠端網址但認不出 GitHub（例如代理位址）要明講，否則看起來像沒有待辦。
        code, url = _run(["git", "remote", "get-url", "origin"], repo)
        if code == 0 and re.match(r"(?!file:)[A-Za-z][\w+.-]*://|[\w.-]+@[\w.-]+:", url.strip()):
            return [(WARN, "公告欄", f"origin 不是 GitHub 位址，待辦未列出：改用 GitHub 連接器查標籤 {BOARD_LABEL}")]
        return []
    issues = fetch(f"repos/{slug}/issues?state=open&labels={BOARD_LABEL}&per_page=100")
    if not isinstance(issues, list):
        return [(WARN, "公告欄", "讀取失敗，待辦未列出（檢查 gh 與網路）")]
    today = today or _taipei_today()
    dated, bad = [], []
    for it in [i for i in issues if "pull_request" not in i]:
        title = it.get("title") or ""
        m = _BOARD_TITLE.match(title)
        try:
            due = dt.date.fromisoformat(m.group(2)).isoformat() if m else ""
        except ValueError:
            due = ""
        if not due:
            bad.append((WARN, "公告欄", f"【格式不符】#{it['number']} {title[:60]}"))
            continue
        state = "已逾期" if due < today else "今天到期" if due == today else "未到期"
        dated.append((due, it["number"], (WARN, "公告欄", f"【{state}】#{it['number']} {m.group(1)} {due}：{m.group(3)[:60]}")))
    return [row for _, _, row in sorted(dated)] + bad


def sync_repo(repo: Path = Path("."), default: str = "main", fetch_only: bool = False):
    """安全拉取後附上公告欄未關閉待辦。"""
    return _sync_git(repo, default=default, fetch_only=fetch_only) + _board_rows(repo)


def _sync_git(repo: Path, default: str = "main", fetch_only: bool = False):
    """fetch 後只做 --ff-only 快轉；絕不 rebase、reset、force，也不覆蓋未提交變更。"""
    code, o = _run(["git", "fetch", "--prune", "origin"], repo, timeout=180)
    if code != 0:
        return [(FAIL, "fetch", o.splitlines()[-1][:160] if o else "失敗")]
    _, br = _run(["git", "branch", "--show-current"], repo)
    if not br:
        return [(WARN, "分支", "detached HEAD，不拉取")]
    _, st = _run(["git", "status", "--porcelain"], repo)
    rows = []
    code, up = _run(["git", "rev-parse", "--abbrev-ref", "@{u}"], repo)
    if code == 0:
        _, ab = _run(["git", "rev-list", "--left-right", "--count", "@{u}...HEAD"], repo)
        behind, ahead = (int(x) for x in ab.split())
        if behind == 0 and ahead == 0:
            rows.append((OK, "同步", f"{br} 已是最新（{up}）"))
        elif behind and ahead:
            rows.append((FAIL, "分叉", f"{br} 與 {up} 分叉（落後 {behind}、領先 {ahead}）：請人工處理，不自動合併"))
        elif ahead:
            rows.append((WARN, "未推送", f"{br} 領先 {up} {ahead} 個 commit"))
        elif st:
            rows.append((WARN, "略過", f"有未提交變更，不拉取（落後 {behind} 個 commit）"))
        elif fetch_only:
            rows.append((WARN, "落後", f"{br} 落後 {up} {behind} 個 commit（--fetch-only 未快轉）"))
        else:
            code, o = _run(["git", "merge", "--ff-only", "@{u}"], repo)
            rows.append((OK, "快轉", f"{br} 已快轉 {behind} 個 commit") if code == 0 else (FAIL, "快轉", o.splitlines()[-1][:160]))
    else:
        rows.append((WARN, "upstream", f"{br} 沒有 upstream（首次推送請用 git push -u）"))
    if br != default and _run(["git", "rev-parse", "--verify", "-q", f"origin/{default}"], repo)[0] == 0:
        if _run(["git", "merge-base", "--is-ancestor", "HEAD", f"origin/{default}"], repo)[0] == 0:
            rows.append((WARN, "分支已併入", f"{br} 已併入 {default}：請切回 {default} 並重新建分支，不要在舊分支上續做"))
        else:
            _, n = _run(["git", "rev-list", "--count", f"HEAD..origin/{default}"], repo)
            if n != "0":
                rows.append((WARN, "落後 main", f"落後 origin/{default} {n} 個 commit：開 PR 前先 merge origin/{default}（不用 rebase）"))
    return rows


def patrol_tools():
    rows = []
    for name, cmd, required, minimum in TOOLS:
        code, o = _run(cmd)
        if code != 0:
            rows.append((FAIL if required else WARN, name, "未安裝"))
            continue
        m = re.search(r"\d+(\.\d+)+", o)
        v = m.group(0) if m else "?"
        if minimum and m and _vtuple(v) < _vtuple(minimum):
            rows.append((FAIL if required else WARN, name, f"{v} < 最低 {minimum}"))
        else:
            rows.append((OK, name, v))
    return rows


def check_installed(repo: Path = Path(".")):
    """比對 pyproject 直接依賴與目前直譯器已安裝的套件與版本（只警告，不安裝）。"""
    p = repo / "pyproject.toml"
    if not p.exists():
        return [(OK, "pyproject.toml", "不存在（此 REPO 不使用）")]
    proj = tomllib.loads(p.read_text(encoding="utf-8")).get("project", {})
    deps = proj.get("dependencies", [])
    rows = [(OK, "pyproject.toml", f"{len(deps)} 個直接依賴，requires-python {proj.get('requires-python', '?')}")]
    want_py = re.search(r"\d+(\.\d+)*", proj.get("requires-python", ""))
    if want_py and _vtuple(".".join(map(str, sys.version_info[:3]))) < _vtuple(want_py.group(0)):
        rows.append((WARN, "python", f"目前 {sys.version.split()[0]} < requires-python {proj['requires-python']}"))
    miss, bad = [], []
    for spec in deps:
        n = _req_name(spec)
        try:
            have = importlib.metadata.version(n)
        except importlib.metadata.PackageNotFoundError:
            miss.append(n)
            continue
        m = re.search(r"(==|>=)\s*([\w.]+)", spec)
        if m and (_vtuple(have) != _vtuple(m.group(2)) if m.group(1) == "==" else _vtuple(have) < _vtuple(m.group(2))):
            bad.append(f"{n} 需 {m.group(1)}{m.group(2)} 實裝 {have}")
    if miss:
        rows.append((FAIL, "已安裝套件", f"缺少 {len(miss)} 個：{', '.join(miss[:8])}（請用 uv sync 或 uv add 對齊）"))
    if bad:
        rows.append((WARN, "套件版本", f"{len(bad)} 個不符：{'; '.join(bad[:5])}"))
    if not miss and not bad:
        rows.append((OK, "已安裝套件", "皆已安裝且版本符合"))
    return rows


def patrol_repo(repo: Path = Path(".")):
    _, br = _run(["git", "branch", "--show-current"], repo)
    _, st = _run(["git", "status", "--porcelain"], repo)
    rows = [(OK if not st else WARN, "git", f"分支 {br or '(detached)'}，{'乾淨' if not st else str(len(st.splitlines())) + ' 個未提交變更'}")]
    code, ab = _run(["git", "rev-list", "--left-right", "--count", "@{u}...HEAD"], repo)
    if code == 0:
        behind, ahead = ab.split()
        rows.append((OK if behind == "0" else WARN, "同步", f"落後 {behind}、領先 {ahead}（先 fetch 才準；可用 --sync）"))
    if (repo / "package.json").exists():
        nm = (repo / "node_modules").exists()
        rows.append((OK if nm else WARN, "node_modules", "已安裝" if nm else "未安裝（bun/npm install）"))
    return patrol_tools() + rows + check_installed(repo)


def protected_branch_issue(branch: str, protected=("main",)):
    return f"目前在受保護分支 {branch}：請先建立工作分支再提交（禁止直接 push main）" if branch in protected else None


def claude_without_rules_warning(files):
    """變更 .claude/ 卻沒有同步動到 rules 或索引時提醒（只警告）。"""
    touched = [f for f in files if f.startswith(".claude/") and not f.startswith(".claude/rules/")]
    ruled = any(f.startswith(".claude/rules/") or f in ("CLAUDE.md", "AGENTS.md") for f in files)
    return "變更了 .claude/ 但沒有動到 rules／索引：請確認已掃描 rules 是否需要更新" if touched and not ruled else None


def print_report(rows) -> int:
    for level, label, msg in rows:
        print(f"{ICON[level]} {label}：{msg}")
    return 1 if any(level == FAIL for level, _, _ in rows) else 0
