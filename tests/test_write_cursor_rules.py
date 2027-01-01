"""Grok Build `.cursor/rules/*.mdc` 由 `.agents/rules/*.md` 產生，且必須保持全文一致。"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "write_cursor_rules.py"


def load_mod():
    spec = importlib.util.spec_from_file_location("write_cursor_rules", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sys.modules["write_cursor_rules"] = mod
    return mod


def _write_rule(repo: Path, name: str, body: str) -> Path:
    rules = repo / ".agents" / "rules"
    rules.mkdir(parents=True, exist_ok=True)
    path = rules / name
    path.write_text(body, encoding="utf-8")
    return path


def test_render_always_apply_copies_full_body():
    mod = load_mod()
    source = "# GCP 永久免費額度（Always Free Tier）作業規範\n\n必須使用 us-central1。\n"
    rendered = mod.render_cursor_rule("gcp-free-tier.md", source)
    assert rendered.startswith("---\n")
    fm_text, body = rendered.split("---\n", 2)[1:]
    meta = yaml.safe_load(fm_text)
    assert meta["alwaysApply"] is True
    assert meta["description"] == "GCP 永久免費額度（Always Free Tier）作業規範"
    assert "globs" not in meta
    assert "必須使用 us-central1。" in body
    assert body.lstrip("\n").startswith("# GCP")


def test_render_strips_agents_front_matter():
    mod = load_mod()
    source = '---\ntrigger: always_on\ndescription: "GCP"\n---\n\n# GCP\n\n免費額度。\n'
    rendered = mod.render_cursor_rule("gcp-free-tier.md", source)
    body = rendered.split("---\n", 2)[2]
    assert "trigger:" not in body
    assert "免費額度。" in body
    assert body.lstrip("\n").startswith("# GCP")


def test_format_globs_quotes_patterns_that_start_with_star():
    mod = load_mod()
    line = mod.format_globs_line(["**/*.py", "pyproject.toml"])
    assert line.startswith('globs: "')
    meta = yaml.safe_load(line)
    assert meta["globs"] == "**/*.py, pyproject.toml"


def test_write_creates_matching_mdc_and_removes_stale(tmp_path):
    mod = load_mod()
    _write_rule(tmp_path, "gcp-free-tier.md", "# GCP\n\n免費額度。\n")
    stale = tmp_path / ".cursor" / "rules"
    stale.mkdir(parents=True)
    (stale / "old-rule.mdc").write_text("stale\n", encoding="utf-8")

    written = mod.write_cursor_rules(tmp_path)
    dest = tmp_path / ".cursor" / "rules" / "gcp-free-tier.mdc"
    assert dest.is_file()
    assert dest.read_text(encoding="utf-8") == mod.render_cursor_rule(
        "gcp-free-tier.md", "# GCP\n\n免費額度。\n"
    )
    assert not (stale / "old-rule.mdc").exists()
    assert any(p.endswith("gcp-free-tier.mdc") for p in written)
    assert mod.find_cursor_sync_issues(tmp_path) == []


def test_check_fails_when_mdc_missing_or_drifted(tmp_path):
    mod = load_mod()
    _write_rule(tmp_path, "knowledge-base.md", "# 知識庫\n\n不要改 raw。\n")
    issues = mod.find_cursor_sync_issues(tmp_path)
    assert any("knowledge-base.mdc" in i for i in issues)

    cursor = tmp_path / ".cursor" / "rules"
    cursor.mkdir(parents=True)
    (cursor / "knowledge-base.mdc").write_text("---\nalwaysApply: true\n---\n\n# 被手改\n", encoding="utf-8")
    issues = mod.find_cursor_sync_issues(tmp_path)
    assert any("不一致" in i for i in issues)

    (cursor / "orphan.mdc").write_text("---\nalwaysApply: true\n---\n", encoding="utf-8")
    issues = mod.find_cursor_sync_issues(tmp_path)
    assert any("orphan.mdc" in i for i in issues)


def test_plain_md_in_cursor_rules_is_reported(tmp_path):
    mod = load_mod()
    _write_rule(tmp_path, "gcp-free-tier.md", "# GCP\n")
    mod.write_cursor_rules(tmp_path)
    (tmp_path / ".cursor" / "rules" / "gcp-free-tier.md").write_text("# ignored\n", encoding="utf-8")
    issues = mod.find_cursor_sync_issues(tmp_path)
    assert any(".md" in i and "忽略" in i for i in issues)


def test_cli_check_exits_nonzero_on_drift(tmp_path):
    mod = load_mod()
    _write_rule(tmp_path, "gcp-free-tier.md", "# GCP\n")
    assert mod.main(["--check"], repo_root=tmp_path) == 1
    assert mod.main(["--write"], repo_root=tmp_path) == 0
    assert mod.main(["--check"], repo_root=tmp_path) == 0


def test_repo_cursor_rules_match_agents_rules():
    mod = load_mod()
    issues = mod.find_cursor_sync_issues(REPO_ROOT)
    assert issues == [], issues
    expected = {p.stem + ".mdc" for p in (REPO_ROOT / ".agents" / "rules").glob("*.md")}
    actual = {p.name for p in (REPO_ROOT / ".cursor" / "rules").glob("*.mdc")}
    assert actual == expected
    for mdc in sorted((REPO_ROOT / ".cursor" / "rules").glob("*.mdc")):
        text = mdc.read_text(encoding="utf-8")
        fm = yaml.safe_load(text.split("---\n", 2)[1])
        source = (REPO_ROOT / ".agents" / "rules" / f"{mdc.stem}.md").read_text(encoding="utf-8")
        body = text.split("---\n", 2)[2]
        assert mod._rule_body(source).strip() in body
        if fm.get("alwaysApply") is True:
            continue
        globs = fm.get("globs")
        assert globs, f"{mdc.name} 不是 alwaysApply 時必須有 globs"


def test_repo_agents_md_points_to_cursor_rules():
    """入口必須指向產生後的 .cursor/rules/*.mdc，不可再走 CLAUDE.md 或 .claude/rules。"""
    agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "Grok Build 讀本檔與 `.cursor/rules/*.mdc`" in agents
    assert "@[CLAUDE.md]" not in agents
    assert "](CLAUDE.md)" not in agents
    assert "](.claude/rules/" not in agents
    assert "@.claude/rules/" not in agents
    assert not (REPO_ROOT / "CLAUDE.md").exists()
    assert not (REPO_ROOT / ".claude").exists()
    for rf in sorted((REPO_ROOT / ".agents" / "rules").glob("*.md")):
        mdc_rel = f".cursor/rules/{rf.stem}.mdc"
        assert mdc_rel in agents, mdc_rel
        assert (REPO_ROOT / mdc_rel).is_file(), mdc_rel
        assert rf.name in agents, rf.name
