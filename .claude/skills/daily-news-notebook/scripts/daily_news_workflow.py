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
import time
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
    t0 = time.monotonic()
    repo_root = Path(_workspaces[0]) if _workspaces else Path.cwd()
    lib = _load_graph_lib(repo_root)

    dry_run = bool(_args.get("dry_run", False))
    post_issue = bool(_args.get("post_issue", not dry_run))
    auto_retry_missing = bool(_args.get("auto_retry_missing", False))
    chunk_size = int(_args.get("chunk_size", lib.DEFAULT_CHUNK_SIZE))
    max_chunk_bytes = int(_args.get("max_chunk_bytes", lib.DEFAULT_MAX_CHUNK_BYTES))
    backfill_note = _args.get("backfill_note")
    bucket_limit = _args.get("bucket_limit")

    specs = lib.BUCKET_SPECS
    if bucket_limit is not None:
        specs = tuple(replace(s, limit=int(bucket_limit)) for s in specs)

    # ── Phase 1: Fan-out 並行抓取各分桶（純 Python，零 LLM Token）──
    _phase(f"Phase 1: Parallel Fetch ({len(specs)} Buckets)")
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
        elapsed = time.monotonic() - t0
        report = lib.build_issue_report(
            merge,
            notebook_name="notebooks/DRY_RUN",
            notebook_url=None,
            notebook_verified=True,
            submitted_count=len(merge.sources),
            active_count=len(merge.sources),
            failed_count=0,
            backfill_note=backfill_note or "DRY RUN（未建立筆記本、未寫入來源、未留言）",
            elapsed_seconds=elapsed,
        )
        print(report)
        return {
            "dry_run": True,
            "notebook_title": merge.notebook_title,
            "sources_count": len(merge.sources),
            "failed_buckets": len(merge.failed_buckets),
            "elapsed_seconds": round(elapsed, 2),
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
            failure_reason=f"{len(specs)} 道抓取全數失敗或合併後有效文章數為 0，已略過建立空筆記本",
            backfill_note=backfill_note,
            elapsed_seconds=time.monotonic() - t0,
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
            elapsed_seconds=time.monotonic() - t0,
        )
        if post_issue:
            ok, msg = await _post_issue_comment(repo_root, report)
            _log(f"Issue #41 回報：{'成功' if ok else '失敗'} ({msg})")
        print(report)
        return {"ok": False, "reason": "create_notebook_failed"}

    notebook_url = nb_result.get("notebook_url") or None
    notebook_name = lib.normalize_notebook_name(nb_result["notebook_name"], notebook_url)
    _log(f"已建立筆記本：{notebook_name}")

    import_schema = {
        "type": "object",
        "properties": {
            "submitted": {"type": "integer"},
            "errors": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["submitted", "errors"],
    }

    async def _import_batches(
        items: list[dict[str, Any]],
        *,
        role_prefix: str,
    ) -> tuple[int, list[str]]:
        batch_dir = Path(tempfile.mkdtemp(prefix=f"daily_news_{role_prefix.lower()}_"))
        sub_total = 0
        errs: list[str] = []
        try:
            chunk_paths = lib.write_source_chunks(
                items,
                out_dir=batch_dir,
                chunk_size=chunk_size,
                max_bytes=max_chunk_bytes,
            )
            _log(
                f"{role_prefix}：切分為 {len(chunk_paths)} 個批次"
                f"（每批最多 {chunk_size} 筆且 ≤ {max_chunk_bytes} bytes）並行匯入..."
            )

            def _make_importer(chunk_file: Path):
                return _agent(
                    prompt=(
                        f"Read the complete JSON array in `{chunk_file}` using `read_file` "
                        "(the file is guaranteed compact and under the read_file byte limit). "
                        f"For EVERY item `source_obj` in that array, call the `gemini-notebook` MCP tool `create_source` with:\n"
                        f'Arguments: {{"parent": "{notebook_name}", "source": source_obj}}\n'
                        "Do NOT skip any item and do NOT modify `displayName`, `mimeType`, `textContent`, or `webContent`. "
                        "If a single `create_source` call fails, record a concise error string and continue importing the remaining items. "
                        "When all items in the file are processed, call `finish` with `{submitted, errors}`."
                    ),
                    schema=import_schema,
                    role=f"{role_prefix} {chunk_file.stem}",
                    model="flash_lite",
                )

            batch_results = await _parallel(chunk_paths, _make_importer)
            for idx, bres in enumerate(batch_results, start=1):
                sub_total += int(bres["submitted"])
                errs.extend(bres["errors"])
                _log(
                    f"  - {role_prefix} batch {idx:02d}: "
                    f"submitted={bres['submitted']}, errors={len(bres['errors'])}"
                )
        finally:
            shutil.rmtree(batch_dir, ignore_errors=True)
        return sub_total, errs

    # ── Phase 4: 並行批次匯入來源（多個隔離 flash_lite Agent）──
    _phase("Phase 4: Parallel Batch Import")
    submitted_count, import_errors = await _import_batches(
        merge.sources, role_prefix="Import"
    )
    retry_submitted_count = 0

    # ── Phase 5: 驗收迴圈（依 list_sources displayName 確定性對帳＋漏送自動補齊）──
    _phase("Phase 5: Verification Loop")
    verify_schema = {
        "type": "object",
        "properties": {
            "active_names": {"type": "array", "items": {"type": "string"}},
            "failed_names": {"type": "array", "items": {"type": "string"}},
            "processing_names": {"type": "array", "items": {"type": "string"}},
            "notebook_exists": {"type": "boolean"},
            "error": {"type": "string"},
        },
        "required": [
            "active_names",
            "failed_names",
            "processing_names",
            "notebook_exists",
            "error",
        ],
    }

    async def _run_verify(attempt_label: str) -> tuple[dict[str, Any], Any]:
        res = await _agent(
            prompt=(
                f"Verify NotebookLM ingestion for `{notebook_name}` (`{merge.notebook_title}`):\n"
                f'1. Call `gemini-notebook` MCP `list_sources` with `{{"parent": "{notebook_name}", "pageSize": 100}}`. '
                "If `nextPageToken` is returned, keep paginating until all sources are fetched. "
                "For EVERY returned source, put its exact `displayName` string into `active_names`, "
                "`failed_names`, or `processing_names` according to its state (`ACTIVE`, `FAILED`, `PROCESSING`). "
                "Do NOT summarize or truncate the lists.\n"
                f'2. Call `gemini-notebook` MCP `list_notebooks` with `{{"pageSize": 20}}`. '
                f"Set `notebook_exists` to true ONLY if `{notebook_name}` with displayName `{merge.notebook_title}` appears in the returned list.\n"
                "If either MCP call fails, put the error message in `error`. Return the exact lists via `finish`."
            ),
            schema=verify_schema,
            role=f"Verify Ingestion ({attempt_label})",
            model="flash_lite",
        )
        recon = lib.reconcile_sources(
            merge.sources,
            active_names=res["active_names"],
            failed_names=res["failed_names"],
            processing_names=res["processing_names"],
        )
        _log(
            f"驗收（{attempt_label}）：exists={res['notebook_exists']}, "
            f"expected={recon.expected_count}, ACTIVE={recon.active_count}, "
            f"FAILED={recon.failed_count}, PROCESSING={recon.processing_count}, "
            f"missing={len(recon.missing_names)}"
        )
        return res, recon

    verify_result, recon = await _run_verify("#1")

    # 預設僅回報漏入庫、不自動補送（避免驗收節點抄錯 displayName 導致重複匯入且無法刪除）
    if recon.missing_sources and not verify_result.get("error"):
        if auto_retry_missing:
            _log(f"偵測到 {len(recon.missing_sources)} 筆來源漏入庫，啟動自動補送...")
            retry_sub, retry_errs = await _import_batches(
                recon.missing_sources, role_prefix="RetryImport"
            )
            retry_submitted_count = retry_sub
            submitted_count += retry_sub
            import_errors.extend(retry_errs)
            verify_result, recon = await _run_verify("post-retry")
        else:
            _log(
                f"偵測到 {len(recon.missing_sources)} 筆來源未出現在 list_sources（預設不自動補送，僅於回報揭露）"
            )

    # 若仍有 PROCESSING，等待 10 秒再重查一次
    if recon.processing_count > 0 and not verify_result.get("error"):
        await asyncio.sleep(10)
        verify_result, recon = await _run_verify("post-processing")

    # ── Phase 6: 彙整與回報 Issue #41（純 Python）──
    _phase("Phase 6: Report to Issue #41")
    elapsed = time.monotonic() - t0
    failure_reason = verify_result.get("error") or None
    report = lib.build_issue_report(
        merge,
        notebook_name=notebook_name,
        notebook_url=notebook_url,
        notebook_verified=bool(verify_result["notebook_exists"]),
        submitted_count=submitted_count,
        active_count=recon.active_count,
        failed_count=recon.failed_count,
        processing_count=recon.processing_count,
        failure_reason=failure_reason,
        backfill_note=backfill_note,
        import_errors=import_errors,
        elapsed_seconds=elapsed,
        missing_names=recon.missing_names,
        retry_submitted_count=retry_submitted_count,
    )
    if post_issue:
        ok, msg = await _post_issue_comment(repo_root, report)
        _log(f"Issue #41 回報：{'成功' if ok else '失敗'} ({msg})")

    print(report)
    return {
        "ok": bool(verify_result["notebook_exists"])
        and recon.active_count > 0
        and len(recon.missing_names) <= max(1, int(submitted_count * lib.PARTIAL_INGEST_MISSING_RATIO)),
        "notebook_name": notebook_name,
        "expected": recon.expected_count,
        "active": recon.active_count,
        "failed": recon.failed_count,
        "processing": recon.processing_count,
        "missing": len(recon.missing_names),
        "elapsed_seconds": round(elapsed, 2),
    }


await run_daily_news_graph()  # noqa: F704
