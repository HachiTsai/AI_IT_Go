import importlib.util
import subprocess
from pathlib import Path

_spec = importlib.util.spec_from_file_location("repo_health", Path(__file__).parent.parent / "repo_health.py")
rh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rh)


def _git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _make_pair(tmp_path):
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    a, b = tmp_path / "a", tmp_path / "b"
    _git(tmp_path, "clone", "-q", str(bare), str(a))
    (a / "f.txt").write_text("1", encoding="utf-8")
    _git(a, "add", ".")
    _git(a, "commit", "-qm", "init")
    _git(a, "push", "-q", "-u", "origin", "main")
    _git(tmp_path, "clone", "-q", str(bare), str(b))
    return a, b


def _push_more(a, name="g.txt"):
    (a / name).write_text("2", encoding="utf-8")
    _git(a, "add", ".")
    _git(a, "commit", "-qm", "more")
    _git(a, "push", "-q")


def test_sync_fast_forwards_clean_repo(tmp_path):
    a, b = _make_pair(tmp_path)
    _push_more(a)
    rows = rh.sync_repo(b)
    assert any(s == rh.OK and k == "快轉" for s, k, _ in rows)
    assert (b / "g.txt").exists()


def test_sync_skips_dirty_repo(tmp_path):
    a, b = _make_pair(tmp_path)
    _push_more(a)
    (b / "f.txt").write_text("local", encoding="utf-8")
    rows = rh.sync_repo(b)
    assert any(k == "略過" for _, k, _ in rows)
    assert (b / "f.txt").read_text(encoding="utf-8") == "local"
    assert not (b / "g.txt").exists()


def test_sync_reports_divergence_without_merging(tmp_path):
    a, b = _make_pair(tmp_path)
    _push_more(a)
    (b / "h.txt").write_text("x", encoding="utf-8")
    _git(b, "add", ".")
    _git(b, "commit", "-qm", "local")
    rows = rh.sync_repo(b)
    assert any(s == rh.FAIL and k == "分叉" for s, k, _ in rows)
    assert not (b / "g.txt").exists()


def test_sync_flags_merged_feature_branch(tmp_path):
    a, b = _make_pair(tmp_path)
    _git(b, "checkout", "-q", "-b", "feat")
    rows = rh.sync_repo(b)
    assert any(k == "分支已併入" for _, k, _ in rows)


def test_check_installed_flags_missing_package(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname="x"\nrequires-python=">=3.11"\ndependencies=["no-such-pkg-xyz==1.0"]\n', encoding="utf-8")
    rows = rh.check_installed(tmp_path)
    assert any(s == rh.FAIL and "no-such-pkg-xyz" in d for s, _, d in rows)


def test_guards():
    assert rh.protected_branch_issue("main")
    assert rh.protected_branch_issue("feat") is None
    assert rh.claude_without_rules_warning([".claude/skills/a/x.py"])
    assert rh.claude_without_rules_warning([".claude/skills/a/x.py", ".claude/rules/r.md"]) is None


# ── 公告欄待辦 ──────────────────────────────
def test_board_rows_sorted_by_due_date_with_status(tmp_path):
    a, b = _make_pair(tmp_path)
    assert rh._board_rows(b, fetch=lambda p: 1 / 0) == []  # 非 GitHub repo 不呼叫 fetch
    _git(b, "remote", "set-url", "origin", "https://github.com/o/r")
    seen = []

    def fetch(path):
        seen.append(path)
        return [
            {"number": 12, "title": "[Claude][2026-12-05] 之後的事"},
            {"number": 10, "title": "[agy][2026-11-30] 過期的事"},
            {"number": 11, "title": "[Hachi][2026-12-02] 今天的事"},
            {"number": 13, "title": "沒有照格式寫"},
            {"number": 14, "title": "[Claude][2026-13-40] 不存在的日期"},
            {"number": 15, "title": "[Claude][2026-12-01] 某個 PR", "pull_request": {}},
        ]

    rows = rh._board_rows(b, fetch=fetch, today="2026-12-02")
    assert [(k, d) for _, k, d in rows] == [
        ("公告欄", "【已逾期】#10 agy 2026-11-30：過期的事"),
        ("公告欄", "【今天到期】#11 Hachi 2026-12-02：今天的事"),
        ("公告欄", "【未到期】#12 Claude 2026-12-05：之後的事"),
        ("公告欄", "【格式不符】#13 沒有照格式寫"),
        ("公告欄", "【格式不符】#14 [Claude][2026-13-40] 不存在的日期"),
    ]
    assert seen == ["repos/o/r/issues?state=open&labels=board-todo&per_page=100"]


def test_board_rows_report_read_failure_instead_of_looking_empty(tmp_path):
    a, b = _make_pair(tmp_path)
    _git(b, "remote", "set-url", "origin", "https://github.com/o/r")
    assert rh._board_rows(b, fetch=lambda p: None) == [(rh.WARN, "公告欄", "讀取失敗，待辦未列出（檢查 gh 與網路）")]
    assert rh._board_rows(b, fetch=lambda p: []) == []


def test_board_today_uses_taipei_date():
    utc = rh.dt.datetime(2026, 12, 1, 17, 30, tzinfo=rh.dt.timezone.utc)
    assert rh._taipei_today(utc) == "2026-12-02"


def test_sync_includes_board_rows(tmp_path, monkeypatch):
    a, b = _make_pair(tmp_path)
    monkeypatch.setattr(rh, "_board_rows", lambda repo: [(rh.WARN, "公告欄", "X")])
    assert (rh.WARN, "公告欄", "X") in rh.sync_repo(b)


def test_board_rows_report_unrecognized_remote_url(tmp_path):
    a, b = _make_pair(tmp_path)
    for url in ("http://proxy@127.0.0.1:1234/git/o/r", "git@gitlab.example.com:o/r.git"):
        _git(b, "remote", "set-url", "origin", url)
        rows = rh._board_rows(b, fetch=lambda p: 1 / 0)
        assert [(s, k) for s, k, _ in rows] == [(rh.WARN, "公告欄")]
        assert "board-todo" in rows[0][2]
    _git(b, "remote", "set-url", "origin", f"file://{tmp_path / 'remote.git'}")
    assert rh._board_rows(b, fetch=lambda p: 1 / 0) == []
