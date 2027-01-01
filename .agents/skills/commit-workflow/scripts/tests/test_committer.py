import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import committer as c  # noqa: E402


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for cmd in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *cmd], check=True)
    return tmp_path


def test_ensure_coauthor_is_idempotent():
    once = c.ensure_coauthor_line("feat(x): y\n")
    assert once.endswith(c.COAUTHOR_LINE + "\n")
    assert c.ensure_coauthor_line(once) == once


def test_header_validation():
    assert c.HEADER_RE.match("feat(skills): add thing")
    assert c.HEADER_RE.match("fix: no scope")
    assert not c.HEADER_RE.match("purge(x): invented type")


def test_infer_type():
    assert c.infer_commit_type(["a.md"], "") == "docs"
    assert c.infer_commit_type(["tests/test_a.py"], "") == "test"
    assert c.infer_commit_type(["a.py"], "+ fix the bug") == "fix"
    assert c.infer_commit_type(["a.py"], "+x = 1") == "chore"


def test_infer_scope():
    assert c.infer_scope(["docs/a.md", "docs/b.md"]) == "docs"
    assert c.infer_scope(["docs/a.md", "src/b.py"]) == "project"
    assert c.infer_scope(["README.md"]) == "project"


def test_find_sensitive():
    assert c.find_sensitive([".env", "a/b/id_rsa", "src/app.py", "credentials/x.txt"]) == [
        ".env", "a/b/id_rsa", "credentials/x.txt"]


def test_path_matches():
    assert c.path_matches("a/b/c.txt", "a/b")
    assert c.path_matches("x.log", "*.log")
    assert not c.path_matches("ab/c", "a")


def test_auto_quick_commits_without_push(repo):
    (repo / "a.txt").write_text("hi")
    assert c.main(["--auto-quick", "--no-push"]) == 0
    log = subprocess.run(["git", "log", "-1", "--format=%B"], capture_output=True, text=True).stdout
    assert log.startswith("feat(project): update project")
    assert c.COAUTHOR_LINE in log
    assert not (repo / ".git" / "COMMIT_MSG_TEMP").exists()


def test_sensitive_file_blocks_commit(repo):
    (repo / ".env").write_text("K=1")
    assert c.main(["--auto-quick", "--no-push"]) == 1
    assert subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True).returncode != 0


def test_bad_header_rejected(repo):
    (repo / "a.txt").write_text("hi")
    msg = repo / "m.txt"
    msg.write_text("whatever: bad\n")
    assert c.main(["--message-file", str(msg), "--no-push"]) == 1


def test_exclude_and_stage_list(repo):
    (repo / "a.txt").write_text("1")
    (repo / "b.txt").write_text("2")
    assert c.main(["--exclude", "b.txt", "--dry-run", "--auto-quick"]) == 0
    assert c.staged_files() == ["a.txt"]
    assert c.run_git_add(paths=["b.txt"])
    assert c.staged_files() == ["b.txt"]


def test_dry_run_does_not_commit(repo):
    (repo / "a.txt").write_text("hi")
    assert c.main(["--auto-quick", "--dry-run"]) == 0
    assert subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True).returncode != 0


def test_missing_deps_blocks_commit_and_flag_allows(repo):
    (repo / "pyproject.toml").write_text('[project]\nname = "x"\ndependencies = ["pytest==9.1.1"]\n')
    (repo / "app.py").write_text("import os\nimport some_unrecorded_pkg_xyz\n")
    assert c.main(["--auto-quick", "--no-push"]) == 1
    assert c.main(["--auto-quick", "--no-push", "--allow-missing-deps"]) == 0


def test_manifest_sync_and_local_imports(repo):
    rules_dir = repo / ".agents" / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)
    (rules_dir / "python-environment.md").write_text(
        '# Rule\n```toml\n[project]\nname = "x"\ndependencies = ["pytest==9.1.1"]\n```\n'
    )
    (repo / "pyproject.toml").write_text('[project]\nname = "x"\ndependencies = ["pytest==9.1.1", "httpx==0.28.1"]\n')
    (repo / "helper.py").write_text("X = 1\n")
    (repo / "app.py").write_text("import sys\nimport helper\nimport pytest\n")
    sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "scripts"))
    import write_cursor_rules as w  # noqa: E402

    w.write_cursor_rules(repo)
    (repo / "AGENTS.md").write_text(
        "- `.agents/rules/python-environment.md`\n- @[.cursor/rules/python-environment.mdc](.cursor/rules/python-environment.mdc)\n"
    )
    issues = c.find_dependency_issues(["app.py", "helper.py"], repo)
    assert len(issues) == 1
    assert "httpx" in issues[0]
    (rules_dir / "python-environment.md").write_text(
        '# Rule\n```toml\n[project]\nname = "x"\ndependencies = ["pytest==9.1.1", "httpx==0.28.1"]\n```\n'
    )
    w.write_cursor_rules(repo)
    assert c.find_dependency_issues(["app.py", "helper.py"], repo) == []


def test_rule_index_sync_between_agents_rules_and_agents_md(repo):
    agents_rules = repo / ".agents" / "rules"
    agents_rules.mkdir(parents=True, exist_ok=True)
    (agents_rules / "gcp-free-tier.md").write_text("# GCP\n")
    (repo / "CLAUDE.md").write_text("# Index\n")
    (repo / ".agent").mkdir()
    (repo / ".claude").mkdir()

    # 缺 AGENTS.md、殘留 .agent/ 與 .claude/、CLAUDE.md 未刪，外加尚未產生的 .mdc
    start_issues = c.find_rule_sync_issues(repo)
    assert "缺少根目錄 AGENTS.md（入口，需指向 .cursor/rules/*.mdc）" in start_issues
    assert ".agent/ 已廢除，請移除並改用根目錄 AGENTS.md 指向 .cursor/rules/*.mdc" in start_issues
    assert ".claude/ 已廢除，請移除並改用 .agents/" in start_issues
    assert "CLAUDE.md 已廢除，請把內容併入 AGENTS.md 後刪除" in start_issues

    (repo / ".agent").rmdir()
    (repo / ".claude").rmdir()
    (repo / "CLAUDE.md").unlink()
    (repo / "AGENTS.md").write_text("# Bridge\n")  # 未指向 .cursor/rules
    mid_issues = c.find_rule_sync_issues(repo)
    assert ".cursor/rules/gcp-free-tier.mdc 尚未加入 AGENTS.md" in mid_issues
    assert ".agents/rules/gcp-free-tier.md 尚未加入 AGENTS.md 索引中" in mid_issues

    (repo / "AGENTS.md").write_text("- @[CLAUDE.md](CLAUDE.md)\n")  # 仍走 CLAUDE.md
    claude_bridge_issues = c.find_rule_sync_issues(repo)
    assert "AGENTS.md 不可再透過 CLAUDE.md 取得規則，請直接列出 .cursor/rules/*.mdc" in claude_bridge_issues
    assert ".cursor/rules/gcp-free-tier.mdc 尚未加入 AGENTS.md" in claude_bridge_issues

    (repo / "AGENTS.md").write_text("- [gcp-free-tier.md](.claude/rules/gcp-free-tier.md)\n")
    assert "AGENTS.md 不可再指向 .claude/rules/，請改指向 .cursor/rules/*.mdc" in c.find_rule_sync_issues(repo)

    (repo / "AGENTS.md").write_text(
        "- `.agents/rules/gcp-free-tier.md`\n- @[.cursor/rules/gcp-free-tier.mdc](.cursor/rules/gcp-free-tier.mdc)\n"
    )
    issues = c.find_rule_sync_issues(repo)
    assert any("gcp-free-tier.mdc" in i and "不一致" not in i and "尚未加入 AGENTS.md" not in i for i in issues)

    sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "scripts"))
    import write_cursor_rules as w  # noqa: E402

    w.write_cursor_rules(repo)
    assert c.find_rule_sync_issues(repo) == []


def test_cursor_rule_drift_blocks_rule_sync(repo):
    agents_rules = repo / ".agents" / "rules"
    agents_rules.mkdir(parents=True, exist_ok=True)
    (agents_rules / "gcp-free-tier.md").write_text("# GCP\n")
    (repo / "AGENTS.md").write_text(
        "- `.agents/rules/gcp-free-tier.md`\n- @[.cursor/rules/gcp-free-tier.mdc](.cursor/rules/gcp-free-tier.mdc)\n"
    )
    sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "scripts"))
    import write_cursor_rules as w  # noqa: E402

    w.write_cursor_rules(repo)
    dest = repo / ".cursor" / "rules" / "gcp-free-tier.mdc"
    dest.write_text(dest.read_text(encoding="utf-8") + "\n手改\n", encoding="utf-8")
    issues = c.find_rule_sync_issues(repo)
    assert any("不一致" in i for i in issues)
