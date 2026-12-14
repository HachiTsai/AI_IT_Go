"""每日台美新聞日報：抓取 → 建本 → 匯入 → 對帳 → 回報 Issue #41，全程不經 AI 代理。

寫入規則（官方 MCP 沒有刪除功能）：
- 每次執行最多呼叫一次 `create_notebook`。
- 匯入間隔固定以符合每分鐘 20 次配額；只有超過配額直接退避重試；其他失敗先用 `list_sources` 查清單，確定沒寫進去才補送一次。
- 被拒絕的請求不重送；清單讀不到就回報失敗，不補送。

用法：`GEMINI_NOTEBOOK_PROJECT_ID=... uv run python scripts/daily_news_pipeline.py`
加 `--dry-run` 只抓取與合併，不建本、不匯入、不留言。
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import daily_news_graph_lib as lib
from notebooklm_client import NotebookLMClient, NotebookLMError

REPO_ROOT = Path(__file__).resolve().parents[1]
# 官方上限：CreateSource 每位使用者每分鐘 20 次
CREATE_SOURCE_INTERVAL = 3.2
RATE_LIMIT_RETRIES = 5
PROCESSING_POLLS = 6
POLL_SECONDS = 10.0


@dataclass
class Outcome:
    ok: bool
    report: str
    notebook_name: str | None = None
    active_count: int = 0
    missing_names: list[str] = field(default_factory=list)


def _import_one(client: Any, parent: str, source: dict[str, Any], sleep: Callable[[float], None]) -> str:
    for attempt in range(RATE_LIMIT_RETRIES):
        sleep(CREATE_SOURCE_INTERVAL)
        try:
            return client.create_source(parent, source)
        except NotebookLMError as exc:
            if exc.kind != "rate_limited" or attempt == RATE_LIMIT_RETRIES - 1:
                raise
            sleep(min(10.0 * 2**attempt, 60.0))
    raise AssertionError("unreachable")


def _find_missing(expected: list[tuple[dict[str, Any], str | None]], listed: list[dict[str, Any]]) -> list[int]:
    """回傳未入庫項目的索引：先比對資源名稱，沒有資源名稱的再依 displayName 逐一認領。"""
    listed_names = {s.get("name") for s in listed}
    claimed = {resource for _, resource in expected if resource in listed_names}
    unclaimed = Counter(str(s.get("displayName")) for s in listed if s.get("name") not in claimed)
    missing: list[int] = []
    for idx, (source, resource) in enumerate(expected):
        if resource in claimed:
            continue
        title = str(source.get("displayName"))
        if unclaimed[title] > 0:
            unclaimed[title] -= 1
        else:
            missing.append(idx)
    return missing


def _list_settled(client: Any, parent: str, sleep: Callable[[float], None]) -> list[dict[str, Any]]:
    listed = client.list_sources(parent)
    for _ in range(PROCESSING_POLLS):
        if not any(s.get("state") == "PROCESSING" for s in listed):
            break
        sleep(POLL_SECONDS)
        listed = client.list_sources(parent)
    return listed


def ingest(
    client: Any,
    merge: lib.MergeResult,
    *,
    sleep: Callable[[float], None] = time.sleep,
    backfill_note: str | None = None,
    started: float | None = None,
) -> Outcome:
    """建立一本筆記本、匯入並對帳；任何失敗都反映在回報內，不改用其他方法硬做。"""
    started = time.monotonic() if started is None else started
    parent: str | None = None
    url: str | None = None
    exists = False
    submitted = 0
    active = failed = processing = 0
    missing_names: list[str] = [str(s.get("displayName")) for s in merge.sources]
    errors: list[str] = []
    failure: str | None = None

    try:
        name: str = client.create_notebook(merge.notebook_title)
        parent = name
        url = f"https://notebooklm.google.com/notebook/{name.removeprefix('notebooks/')}"

        expected: list[tuple[dict[str, Any], str | None]] = []
        rejected: set[int] = set()
        for idx, source in enumerate(merge.sources):
            resource = None
            try:
                resource = _import_one(client, name, source, sleep)
                submitted += 1
            except NotebookLMError as exc:
                errors.append(str(exc))
                if exc.kind == "rejected":
                    rejected.add(idx)
            expected.append((source, resource))

        listed = _list_settled(client, name, sleep)
        resend = [i for i in _find_missing(expected, listed) if expected[i][1] is None and i not in rejected]
        for idx in resend:
            try:
                expected[idx] = (expected[idx][0], _import_one(client, name, expected[idx][0], sleep))
                submitted += 1
            except NotebookLMError as exc:
                errors.append(f"補送 {exc}")
        if resend:
            listed = _list_settled(client, name, sleep)

        states = Counter(s.get("state") for s in listed)
        active, failed, processing = states["ACTIVE"], states["FAILED"], states["PROCESSING"]
        missing_names = [str(expected[i][0].get("displayName")) for i in _find_missing(expected, listed)]
        exists = any(
            n.get("name") == name and n.get("displayName") == merge.notebook_title for n in client.list_notebooks()
        )
    except NotebookLMError as exc:
        failure = str(exc)

    report = lib.build_issue_report(
        merge,
        notebook_name=parent,
        notebook_url=url,
        notebook_verified=exists,
        submitted_count=submitted,
        active_count=active,
        failed_count=failed,
        processing_count=processing,
        failure_reason=failure,
        backfill_note=backfill_note,
        import_errors=errors,
        elapsed_seconds=time.monotonic() - started,
        missing_names=missing_names if parent and not failure else None,
    )
    partial = len(missing_names) > max(1, int(submitted * lib.PARTIAL_INGEST_MISSING_RATIO))
    ok = failure is None and exists and active > 0 and not partial
    return Outcome(ok=ok, report=report, notebook_name=parent, active_count=active, missing_names=missing_names)


def post_issue_comment(body: str) -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "report.md"
        path.write_text(body, encoding="utf-8")
        proc = subprocess.run(
            ["gh", "issue", "comment", "41", "--repo", "HachiTsai/AI_IT_Go", "--body-file", str(path)],
            capture_output=True,
            text=True,
            timeout=120,
        )
    print(proc.stdout.strip() or proc.stderr.strip(), file=sys.stderr)
    return proc.returncode == 0


def run(args: argparse.Namespace) -> Outcome:
    started = time.monotonic()
    specs = lib.BUCKET_SPECS
    if args.bucket_limit is not None:
        specs = tuple(replace(s, limit=args.bucket_limit) for s in specs)
    merge = lib.merge_and_prepare(asyncio.run(lib.fetch_all_buckets(cwd=REPO_ROOT, specs=specs)))
    if args.title:
        merge.notebook_title = args.title
    if args.max_sources is not None:
        merge.sources = merge.sources[: args.max_sources]

    if args.dry_run:
        counts = f"採用 {len(merge.sources)} 筆（原始 {merge.raw_article_count}，去重 {merge.deduped_count}）"
        return Outcome(ok=bool(merge.sources), report=f"DRY RUN：{merge.notebook_title}，{counts}")

    if not merge.sources:
        report = lib.build_issue_report(
            merge,
            notebook_name=None,
            notebook_url=None,
            notebook_verified=False,
            submitted_count=0,
            active_count=0,
            failed_count=0,
            failure_reason="抓取全數失敗或合併後有效文章數為 0，已略過建立空筆記本",
            backfill_note=args.backfill_note,
            elapsed_seconds=time.monotonic() - started,
        )
        return Outcome(ok=False, report=report)

    return ingest(NotebookLMClient.from_environment(), merge, backfill_note=args.backfill_note, started=started)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="每日台美新聞日報（不經 AI 代理）")
    parser.add_argument("--dry-run", action="store_true", help="只抓取與合併，不寫入、不留言")
    parser.add_argument("--no-post", action="store_true", help="不在 Issue #41 留言")
    parser.add_argument("--bucket-limit", type=int, help="覆寫每桶每區則數（測試用）")
    parser.add_argument("--max-sources", type=int, help="最多匯入幾筆（測試用）")
    parser.add_argument("--title", help="覆寫筆記本名稱（測試用）")
    parser.add_argument("--backfill-note", help="補跑註記")
    args = parser.parse_args(argv)

    try:
        outcome = run(args)
    except Exception as exc:  # 排程沒有人盯著，任何失敗都要回報
        print(f"[pipeline] {exc!r}", file=sys.stderr)
        reason = str(exc) if isinstance(exc, NotebookLMError) else type(exc).__name__
        outcome = Outcome(ok=False, report=f"## ❌ 未成功入庫\n\n- **原因**：{reason}\n")

    print(outcome.report)
    if not (args.dry_run or args.no_post) and not post_issue_comment(outcome.report):
        return 1
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    sys.exit(main())
