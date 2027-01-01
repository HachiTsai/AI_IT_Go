#!/usr/bin/env python3
"""從 `.agents/rules/*.md` 產生 `.cursor/rules/*.mdc`。

Grok Build 與 agy 都讀 `.cursor/rules/*.mdc`（由 `.agents/rules` 產生，不要手改）。
Grok Build 代理視窗與雲端代理只把 `.mdc` 當專案規則，且規則裡的 `@file` 不會載入內容，
所以每份 `.mdc` 必須放入規則全文。不要手改 `.cursor/rules/`，改完正本後執行：

    python scripts/write_cursor_rules.py --write
    python scripts/write_cursor_rules.py --check
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import List, Optional, Sequence

# 六份正本都沒有路徑限定。GCP、提交、專案流程與知識庫安全界線即使沒打開對應檔也要生效，
# 因此全部 alwaysApply。若之後某份改成路徑限定，把 glob 寫進這裡；以 * 開頭的值必須加引號。
RULE_GLOBS: dict[str, tuple[str, ...]] = {}

FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.S)
WRITE_HINT = "請執行 python scripts/write_cursor_rules.py --write，不要手改 .cursor/rules/"


def repo_root_from_script() -> Path:
    return Path(__file__).resolve().parents[1]


def _rule_body(text: str) -> str:
    m = FRONTMATTER_RE.match(text)
    return text[m.end() :] if m else text


def _rule_title(body: str) -> str:
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return "專案規則"


def _yaml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def format_globs_line(globs: Sequence[str]) -> str:
    """Join globs into one YAML line. Always quote so a leading `*` is not an alias."""
    return f"globs: {_yaml_quote(', '.join(globs))}"


def render_cursor_rule(filename: str, rule_text: str) -> str:
    """Build one `.mdc` from an agents rule. Body is the full original text after front matter."""
    body = _rule_body(rule_text)
    title = _rule_title(body)
    stem = Path(filename).stem
    globs = RULE_GLOBS.get(stem, ())
    lines = ["---", f"description: {_yaml_quote(title)}"]
    if globs:
        lines.append(format_globs_line(globs))
        lines.append("alwaysApply: false")
    else:
        lines.append("alwaysApply: true")
    lines.append("---")
    if body and not body.startswith("\n"):
        body = "\n" + body
    if body and not body.endswith("\n"):
        body += "\n"
    return "\n".join(lines) + "\n" + body


def write_cursor_rules(repo_root: Path) -> List[str]:
    """Write `.cursor/rules/*.mdc` from `.agents/rules/*.md` and drop stale `.mdc` files."""
    written: List[str] = []
    rules_dir = repo_root / ".agents" / "rules"
    cursor_rules = repo_root / ".cursor" / "rules"
    cursor_rules.mkdir(parents=True, exist_ok=True)
    expected = set()
    if rules_dir.is_dir():
        for rf in sorted(rules_dir.glob("*.md")):
            dest = cursor_rules / f"{rf.stem}.mdc"
            dest.write_text(render_cursor_rule(rf.name, rf.read_text(encoding="utf-8")), encoding="utf-8")
            written.append(str(dest.relative_to(repo_root)))
            expected.add(dest.name)
    for extra in sorted(cursor_rules.glob("*.mdc")):
        if extra.name not in expected:
            extra.unlink()
            written.append(f"removed {extra.relative_to(repo_root)}")
    return written


def find_cursor_sync_issues(repo_root: Path) -> List[str]:
    """Return problems when `.cursor/rules/*.mdc` drift from `.agents/rules/*.md`."""
    issues: List[str] = []
    agents_rules = repo_root / ".agents" / "rules"
    cursor_rules = repo_root / ".cursor" / "rules"
    rule_files = sorted(agents_rules.glob("*.md")) if agents_rules.is_dir() else []
    expected_mdc = {f"{rf.stem}.mdc" for rf in rule_files}

    if cursor_rules.is_dir():
        for plain in sorted(cursor_rules.glob("*.md")):
            issues.append(
                f".cursor/rules/{plain.name} 是 .md，Grok Build 代理視窗會忽略；請改為同名 .mdc 並寫入規則全文"
            )
        for extra in sorted(cursor_rules.glob("*.mdc")):
            if extra.name not in expected_mdc:
                issues.append(f".cursor/rules/{extra.name} 沒有對應的 .agents/rules/{extra.stem}.md")

    for rf in rule_files:
        dest = cursor_rules / f"{rf.stem}.mdc"
        if not dest.is_file():
            issues.append(f".agents/rules/{rf.name} 在 .cursor/rules/ 沒有對應的 {dest.name}；{WRITE_HINT}")
            continue
        actual = dest.read_text(encoding="utf-8", errors="replace")
        expected = render_cursor_rule(rf.name, rf.read_text(encoding="utf-8", errors="replace"))
        if actual != expected:
            issues.append(f".cursor/rules/{dest.name} 與 .agents/rules/{rf.name} 不一致；{WRITE_HINT}")
    return issues


def main(argv: Optional[Sequence[str]] = None, repo_root: Optional[Path] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="從 .agents/rules 重產 .cursor/rules/*.mdc")
    mode.add_argument("--check", action="store_true", help="只檢查兩邊是否一致（預設）")
    args = parser.parse_args(argv)
    root = repo_root or repo_root_from_script()

    if args.write:
        for path in write_cursor_rules(root):
            print(path)

    issues = find_cursor_sync_issues(root)
    if issues:
        print("❌ .agents/rules 與 .cursor/rules 不一致：", *issues, sep="\n  - ", file=sys.stderr)
        return 1
    print("✅ .cursor/rules/*.mdc 與 .agents/rules/*.md 一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
