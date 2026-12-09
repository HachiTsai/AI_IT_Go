"""每日台美四分桶新聞 Graph Workflow（供 Antigravity `run_workflow` 執行）。

架構拓撲（6 階段）：
- Phase 1 (Fan-out Fetch): 純 Python 並行執行 7 道 google_news_digest.py
- Phase 2 (Merge & Gate): 純 Python 合併、依 resolved_url 去重、分批寫檔與零筆數閘道
- Phase 3 (Create Notebook): 輕量 flash_lite Agent 呼叫 gemini-notebook/create_notebook
- Phase 4 (Parallel Import): 多個隔離 flash_lite Agent 並行批次匯入 create_source
- Phase 5 (Verification Loop): flash_lite Agent 驗證 list_sources + list_notebooks（PROCESSING 自動重試）
- Phase 6 (Report): 純 Python 產生報告並透過 gh issue comment --body-file 回報 Issue #41
"""

from __future__ import annotations

import asyncio
import importlib.util
import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

_G = globals()
_phase = _G["phase"]
_log = _G["log"]
_agent = _G["agent"]
_parallel = _G["parallel"]
_workspaces = _G.get("WORKSPACES") or ()
_args: dict[str, Any] = _G.get("args") or {}


def _load_graph_lib(repo_root: Path):
    lib_path = repo_root / "scripts" / "daily_news_graph_lib.py"
    spec = importlib.util.spec_from_file_location("daily_news_graph_lib", lib_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"無法載入核心模組：{lib_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


async def _post_issue_comment(repo_root: Path, report_md: str) -> tuple[bool, str]:
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".md",
        prefix="daily_news_report_",
        encoding="utf-8",
        delete=False,
    ) as tmp:
        tmp.write(report_md)
        body_path = Path(tmp.name)

    try:
        proc = await asyncio.create_subprocess_exec(
            "gh",
            "issue",
            "comment",
            "41",
            "--repo",
            "HachiTsai/AI_IT_Go",
            "--body-file",
            str(body_path),
            cwd=str(repo_root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await proc.communicate()
        out = stdout_b.decode("utf-8", errors="replace").strip()
        err = stderr_b.decode("utf-8", errors="replace").strip()
        return proc.returncode == 0, out or err
    finally:
        body_path.unlink(missing_ok=True)


async def run_daily_news_graph() -> dict[str, Any]:
    repo_root = Path(_workspaces[0]) if _workspaces else Path.cwd()
    lib = _load_graph_lib(repo_root)

    dry_run = bool(_args.get("dry_run", False))
    post_issue = bool(_args.get("post_issue", not dry_run))
    chunk_size = int(_args.get("chunk_size", lib.DEFAULT_CHUNK_SIZE))
    backfill_note = _args.get("backfill_note")
    bucket_limit = _args.get("bucket_limit")

    specs = lib.BUCKET_SPECS
    if bucket_limit is not None:
        specs = tuple(replace(s, limit=int(bucket_limit)) for s in specs)

    # ── Phase 1: Fan-out 並行抓取 7 個分桶（純 Python，零 LLM Token）──
    _phase("Phase 1: Parallel Fetch (7 Buckets)")
    _log(f"開始並行抓取 {len(specs)} 個分桶（dry_run={dry_run}）...")
    bucket_results = await lib.fetch_all_buckets(cwd=repo_root, specs=specs)
    for res in bucket_results:
        _log(
            f"  - {res.spec.label}: {'OK' if res.ok else 'FAILED'} "
            f"(articles={len(res.articles)}, errors={len(res.errors)})"
        )

    # ── Phase 2: 合併、去重、切批與閘道路由（純 Python）──
    _phase("Phase 2: Merge, Dedupe & Gate")
    merge = lib.merge_and_prepare(bucket_results)
    _log(
        f"合併完成：notebook_title={merge.notebook_title}，"
        f"採用={len(merge.sources)}（原始={merge.raw_article_count}，去重={merge.deduped_count}，略過={merge.skipped_count}）"
    )

    if dry_run:
        report = lib.build_issue_report(
            merge,
            notebook_name="notebooks/DRY_RUN",
            notebook_url=None,
            notebook_verified=True,
            submitted_count=len(merge.sources),
            active_count=len(merge.sources),
            failed_count=0,
            backfill_note=backfill_note or "DRY RUN（未建立筆記本、未寫入來源、未留言）",
        )
        print(report)
        return {
            "dry_run": True,
            "notebook_title": merge.notebook_title,
            "sources_count": len(merge.sources),
            "failed_buckets": len(merge.failed_buckets),
        }

    # 條件邊：全數失敗或有效筆數為 0 → 直接跳 Phase 6 回報失敗，不建立空筆記本
    if len(merge.sources) == 0:
        _phase("Phase 6: Report Failure (Zero Articles)")
        report = lib.build_issue_report(
            merge,
            notebook_name=None,
            notebook_url=None,
            notebook_verified=False,
            submitted_count=0,
            active_count=0,
            failed_count=0,
            failure_reason="7 道抓取全數失敗或合併後有效文章數為 0，已略過建立空筆記本",
            backfill_note=backfill_note,
        )
        if post_issue:
            ok, msg = await _post_issue_comment(repo_root, report)
            _log(f"Issue #41 回報：{'成功' if ok else '失敗'} ({msg})")
        print(report)
        return {"ok": False, "reason": "zero_articles"}

    # ── Phase 3: 建立筆記本（輕量 flash_lite Agent）──
    _phase("Phase 3: Create Notebook")
    create_schema = {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "notebook_name": {"type": "string"},
            "notebook_url": {"type": "string"},
            "error": {"type": "string"},
        },
        "required": ["ok", "notebook_name", "notebook_url", "error"],
    }
    nb_result = await _agent(
        prompt=(
            f"Call the `gemini-notebook` MCP tool `create_notebook` with:\n"
            f'Arguments: {{"notebook": {{"displayName": "{merge.notebook_title}"}}}}\n'
            "Extract the created resource `name` (format `notebooks/<id>`). "
            "Construct `notebook_url` as `https://notebooklm.google.com/notebook/<id>` if `<id>` is available, else empty string. "
            "If the tool fails, set `ok: false` and put the exact error in `error`. "
            "Return only the structured result via `finish`."
        ),
        schema=create_schema,
        role="Create NotebookLM",
        model="flash_lite",
    )

    if not nb_result["ok"] or not nb_result["notebook_name"]:
        _phase("Phase 6: Report Failure (Create Notebook)")
        report = lib.build_issue_report(
            merge,
            notebook_name=nb_result.get("notebook_name") or None,
            notebook_url=nb_result.get("notebook_url") or None,
            notebook_verified=False,
            submitted_count=0,
            active_count=0,
            failed_count=0,
            failure_reason=f"create_notebook 失敗：{nb_result.get('error') or '未知錯誤'}",
            backfill_note=backfill_note,
        )
        if post_issue:
            ok, msg = await _post_issue_comment(repo_root, report)
            _log(f"Issue #41 回報：{'成功' if ok else '失敗'} ({msg})")
        print(report)
        return {"ok": False, "reason": "create_notebook_failed"}

    notebook_name = nb_result["notebook_name"]
    notebook_url = nb_result.get("notebook_url") or None
    _log(f"已建立筆記本：{notebook_name}")

    # ── Phase 4: 並行批次匯入來源（多個隔離 flash_lite Agent）──
    _phase("Phase 4: Parallel Batch Import")
    tmp_dir = Path(tempfile.mkdtemp(prefix="daily_news_chunks_"))
    import_errors: list[str] = []
    submitted_count = 0
    try:
        chunk_paths = lib.write_source_chunks(
            merge.sources, out_dir=tmp_dir, chunk_size=chunk_size
        )
        _log(f"切分為 {len(chunk_paths)} 個批次（每批最多 {chunk_size} 筆）並行匯入...")

        import_schema = {
            "type": "object",
            "properties": {
                "submitted": {"type": "integer"},
                "errors": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["submitted", "errors"],
        }

        def _make_importer(chunk_file: Path):
            return _agent(
                prompt=(
                    f"Read the JSON array in `{chunk_file}` using `read_file`. "
                    f"For EACH item `source_obj` in that array, call the `gemini-notebook` MCP tool `create_source` with:\n"
                    f'Arguments: {{"parent": "{notebook_name}", "source": source_obj}}\n'
                    "Do NOT modify `displayName`, `mimeType`, `textContent`, or `webContent`. "
                    "If a single `create_source` call fails, record a concise error string and continue importing the remaining items. "
                    "When all items in the file are processed, call `finish` with `{submitted, errors}`."
                ),
                schema=import_schema,
                role=f"Import {chunk_file.stem}",
                model="flash_lite",
            )

        batch_results = await _parallel(chunk_paths, _make_importer)
        for idx, bres in enumerate(batch_results, start=1):
            submitted_count += int(bres["submitted"])
            import_errors.extend(bres["errors"])
            _log(
                f"  - batch {idx:02d}: submitted={bres['submitted']}, errors={len(bres['errors'])}"
            )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    # ── Phase 5: 驗收迴圈（list_sources + list_notebooks，PROCESSING 自動重試）──
    _phase("Phase 5: Verification Loop")
    verify_schema = {
        "type": "object",
        "properties": {
            "active": {"type": "integer"},
            "failed": {"type": "integer"},
            "processing": {"type": "integer"},
            "notebook_exists": {"type": "boolean"},
            "error": {"type": "string"},
        },
        "required": ["active", "failed", "processing", "notebook_exists", "error"],
    }

    verify_result: dict[str, Any] = {
        "active": 0,
        "failed": 0,
        "processing": 0,
        "notebook_exists": False,
        "error": "",
    }
    for attempt in range(1, 3):
        verify_result = await _agent(
            prompt=(
                f"Verify NotebookLM ingestion for `{notebook_name}` (`{merge.notebook_title}`):\n"
                f'1. Call `gemini-notebook` MCP `list_sources` with `{{"parent": "{notebook_name}", "pageSize": 100}}`. '
                "If `nextPageToken` is returned, keep paginating until all sources are counted. "
                "Count exact totals of `ACTIVE`, `FAILED`, and `PROCESSING` states.\n"
                f'2. Call `gemini-notebook` MCP `list_notebooks` with `{{"pageSize": 20}}`. '
                f"Set `notebook_exists` to true ONLY if `{notebook_name}` with displayName `{merge.notebook_title}` appears in the returned list.\n"
                "If either MCP call fails, put the error message in `error`. Return the counts via `finish`."
            ),
            schema=verify_schema,
            role=f"Verify Ingestion #{attempt}",
            model="flash_lite",
        )
        _log(
            f"驗收第 {attempt} 次：exists={verify_result['notebook_exists']}, "
            f"ACTIVE={verify_result['active']}, FAILED={verify_result['failed']}, "
            f"PROCESSING={verify_result['processing']}"
        )
        if verify_result["processing"] == 0 or attempt == 2:
            break
        await asyncio.sleep(10)

    # ── Phase 6: 彙整與回報 Issue #41（純 Python）──
    _phase("Phase 6: Report to Issue #41")
    failure_reason = verify_result.get("error") or None
    report = lib.build_issue_report(
        merge,
        notebook_name=notebook_name,
        notebook_url=notebook_url,
        notebook_verified=bool(verify_result["notebook_exists"]),
        submitted_count=submitted_count,
        active_count=int(verify_result["active"]),
        failed_count=int(verify_result["failed"]),
        processing_count=int(verify_result["processing"]),
        failure_reason=failure_reason,
        backfill_note=backfill_note,
        import_errors=import_errors,
    )
    if post_issue:
        ok, msg = await _post_issue_comment(repo_root, report)
        _log(f"Issue #41 回報：{'成功' if ok else '失敗'} ({msg})")

    print(report)
    return {
        "ok": bool(verify_result["notebook_exists"]) and int(verify_result["active"]) > 0,
        "notebook_name": notebook_name,
        "active": int(verify_result["active"]),
        "failed": int(verify_result["failed"]),
        "processing": int(verify_result["processing"]),
    }


await run_daily_news_graph()  # noqa: F704
