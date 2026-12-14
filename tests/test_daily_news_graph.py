"""單元測試：scripts/daily_news_graph_lib.py。"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import daily_news_graph_lib as lib  # noqa: E402


def _make_article(
    url: str,
    *,
    title: str = "測試新聞標題",
    source: str = "中央社",
    region: str = "TW",
    published_at: str = "2026-12-09T08:00:00+08:00",
    delivery: str = "text",
    resolve_ok: bool = True,
    excerpt: str = "這是一段完整的測試新聞正文內容。",
) -> dict:
    return {
        "region": region,
        "title": title,
        "source": source,
        "published_at": published_at,
        "resolved_url": url,
        "resolve_ok": resolve_ok,
        "delivery": delivery,
        "excerpt": excerpt,
    }


def test_bucket_specs_match_skill_definition():
    assert len(lib.BUCKET_SPECS) == 10
    for spec in lib.BUCKET_SPECS:
        cmd = spec.build_command()
        assert "--prefer-text" in cmd
        assert "--max-chars" in cmd
        assert "6000" in cmd
        assert "-f" in cmd
        assert "json" in cmd
    # 桶1 頭條不帶 -q（TW+US 各 3 則），其餘 9 桶都帶 -q；總配額維持 64 則
    assert "-q" not in lib.BUCKET_SPECS[0].build_command()
    assert lib.BUCKET_SPECS[0].limit == 3
    for spec in lib.BUCKET_SPECS[1:]:
        assert "-q" in spec.build_command()
    total_quota = sum(
        spec.limit * len(spec.region.split(",")) for spec in lib.BUCKET_SPECS
    )
    assert total_quota == 64
    tags = {spec.bucket_tag for spec in lib.BUCKET_SPECS}
    assert {"頭條", "政策", "總經", "產業", "前瞻", "AI資料中心"} == tags


def test_build_source_payload_text_and_url_and_skip():
    text_art = _make_article("https://example.com/a", source="經濟日報", region="TW")
    payload = lib.build_source_payload(text_art, "政策")
    assert payload is not None
    assert payload["displayName"] == "[政策-TW] 測試新聞標題 - 經濟日報"
    assert payload["mimeType"] == "text/plain"
    content = payload["textContent"]["content"]
    assert "標題：測試新聞標題" in content
    assert "媒體：經濟日報" in content
    assert "地區：TW" in content
    assert "來源網址：https://example.com/a" in content
    assert "這是一段完整的測試新聞正文內容。" in content

    url_art = _make_article(
        "https://example.com/b",
        source="Reuters",
        region="US",
        delivery="url",
        resolve_ok=True,
        excerpt="",
    )
    url_payload = lib.build_source_payload(url_art, "產業")
    assert url_payload == {
        "displayName": "[產業-US] 測試新聞標題 - Reuters",
        "webContent": {"url": "https://example.com/b"},
    }

    skip_art = _make_article("https://example.com/c", delivery="skip", excerpt="")
    assert lib.build_source_payload(skip_art, "頭條") is None

    unresolved_url_art = _make_article(
        "https://example.com/d", delivery="url", resolve_ok=False, excerpt=""
    )
    assert lib.build_source_payload(unresolved_url_art, "頭條") is None


def test_merge_and_prepare_dedupes_keeps_first_and_handles_failed_bucket():
    spec_head = lib.BUCKET_SPECS[0]
    spec_pol = lib.BUCKET_SPECS[1]
    spec_mac = lib.BUCKET_SPECS[3]

    results = [
        lib.BucketRunResult(
            spec=spec_head,
            returncode=0,
            notebook_title="2026-12-09_新聞日報",
            articles=[
                _make_article("https://example.com/dup", title="頭條版本"),
                _make_article("https://www.reuters.com/tech/1", source="Reuters", region="US"),
            ],
            errors=["HTTP 429 Too Many Requests on foo"],
        ),
        lib.BucketRunResult(
            spec=spec_pol,
            returncode=1,
            errors=["HTTP 429 rate limited", "Reuters fetch blocked"],
        ),
        lib.BucketRunResult(
            spec=spec_mac,
            returncode=0,
            notebook_title="2026-12-09_新聞日報",
            articles=[
                _make_article("https://example.com/dup", title="總經重複版本"),
                _make_article("https://example.com/unique", title="總經獨家"),
            ],
            errors=[],
        ),
    ]

    merge = lib.merge_and_prepare(results)
    assert merge.notebook_title == "2026-12-09_新聞日報"
    assert len(merge.sources) == 3
    assert merge.deduped_count == 1
    # 保留第一筆（頭條版本）
    assert merge.sources[0]["displayName"].startswith("[頭條-TW] 頭條版本")
    assert len(merge.failed_buckets) == 1
    assert merge.failed_buckets[0]["label"] == spec_pol.label
    assert merge.error_summary["total_429"] == 2
    assert merge.error_summary["reuters_articles"] == 1
    assert merge.error_summary["reuters_errors_count"] == 1


def test_merge_and_prepare_all_failed_uses_fallback_title():
    results = [
        lib.BucketRunResult(spec=spec, returncode=1, errors=["boom"])
        for spec in lib.BUCKET_SPECS
    ]
    fixed_now = datetime(2026, 12, 9, 8, 30, tzinfo=lib.TAIPEI_TZ)
    merge = lib.merge_and_prepare(results, now=fixed_now)
    assert merge.notebook_title == "2026-12-09_新聞日報"
    assert merge.sources == []
    assert len(merge.failed_buckets) == 10


def test_write_source_chunks(tmp_path: Path):
    sources = [{"displayName": f"新聞 {i}"} for i in range(25)]
    chunks = lib.write_source_chunks(sources, out_dir=tmp_path, chunk_size=10)
    assert len(chunks) == 3
    assert [len(json.loads(c.read_text(encoding="utf-8"))) for c in chunks] == [10, 10, 5]

    with pytest.raises(ValueError):
        lib.write_source_chunks(sources, out_dir=tmp_path, chunk_size=0)
    with pytest.raises(ValueError):
        lib.write_source_chunks(sources, out_dir=tmp_path, max_bytes=0)


def test_write_source_chunks_respects_max_bytes_limit(tmp_path: Path):
    # 模擬每篇約 15 KB 中文正文（6000 字元級別），驗證每個 chunk 嚴格小於 max_bytes
    big_text = "台股與美股財經新聞正文測試" * 400  # ~14.4 KB UTF-8
    sources = [
        {"displayName": f"[總經-TW] 新聞 {i}", "textContent": {"content": big_text}}
        for i in range(6)
    ]
    chunks = lib.write_source_chunks(
        sources, out_dir=tmp_path, chunk_size=10, max_bytes=32_000
    )
    # 每批最多 2 篇（~29 KB < 32 KB），共 3 批
    assert len(chunks) == 3
    recovered: list[dict] = []
    for c in chunks:
        raw = c.read_bytes()
        assert len(raw) <= 32_000
        recovered.extend(json.loads(raw.decode("utf-8")))
    assert len(recovered) == 6

    # 單篇超過 max_bytes 時應獨自成檔，不應卡死或漏掉
    huge = [{"displayName": "超大單篇", "textContent": {"content": "字" * 20000}}]
    huge_chunks = lib.write_source_chunks(
        huge, out_dir=tmp_path / "huge", chunk_size=4, max_bytes=10_000
    )
    assert len(huge_chunks) == 1
    assert len(json.loads(huge_chunks[0].read_text(encoding="utf-8"))) == 1


def test_reconcile_sources_detects_missing_and_counts_accurately():
    expected = [
        {"displayName": "[頭條-TW] A"},
        {"displayName": "[政策-TW] B"},
        {"displayName": "[總經-US] C"},
        {"displayName": "[產業-US] D"},
    ]
    recon = lib.reconcile_sources(
        expected,
        active_names=["[頭條-TW] A", "[總經-US] C"],
        failed_names=["[產業-US] D"],
        processing_names=[],
    )
    assert recon.expected_count == 4
    assert recon.active_count == 2
    assert recon.failed_count == 1
    assert recon.processing_count == 0
    assert recon.missing_names == ["[政策-TW] B"]
    assert recon.missing_sources == [{"displayName": "[政策-TW] B"}]


def test_format_elapsed_and_report_metadata():
    assert lib.format_elapsed(42.34) == "42.3 秒"
    assert lib.format_elapsed(125.6) == "2 分 5.6 秒（125.6 秒）"

    results = [
        lib.BucketRunResult(
            spec=lib.BUCKET_SPECS[0],
            returncode=0,
            notebook_title="2026-12-13_新聞日報",
            articles=[_make_article("https://example.com/1")],
            errors=[],
        )
    ]
    merge = lib.merge_and_prepare(results)
    report = lib.build_issue_report(
        merge,
        notebook_name="notebooks/abc123",
        notebook_url="https://notebooklm.google.com/notebook/abc123",
        notebook_verified=True,
        submitted_count=61,
        active_count=59,
        failed_count=0,
        elapsed_seconds=95.2,
        missing_names=["[政策-TW] 漏網新聞 A", "[總經-US] 漏網新聞 B"],
        retry_submitted_count=3,
    )
    assert "含補送 3 筆" in report
    assert "對帳漏入庫" in report
    assert "漏網新聞 A" in report
    assert "總耗時" in report
    assert "1 分 35.2 秒（95.2 秒）" in report


def test_build_issue_report_success_and_failure_flags():
    results = [
        lib.BucketRunResult(
            spec=lib.BUCKET_SPECS[0],
            returncode=0,
            notebook_title="2026-12-09_新聞日報",
            articles=[_make_article("https://example.com/1")],
            errors=[],
        )
    ]
    merge = lib.merge_and_prepare(results)

    ok_report = lib.build_issue_report(
        merge,
        notebook_name="notebooks/abc123",
        notebook_url="https://notebooklm.google.com/notebook/abc123",
        notebook_verified=True,
        submitted_count=55,
        active_count=52,
        failed_count=3,
    )
    assert "## ✅ 每日台美新聞日報入庫完成" in ok_report
    assert "達標（≥ 50 則）" in ok_report
    assert "`ACTIVE`: 52 / `FAILED`: 3" in ok_report

    fail_report = lib.build_issue_report(
        merge,
        notebook_name="notebooks/abc123",
        notebook_url=None,
        notebook_verified=False,
        submitted_count=10,
        active_count=0,
        failed_count=10,
    )
    assert "## ❌ 未成功入庫" in fail_report
    assert "list_notebooks 未找到當天筆記本" in fail_report


def test_normalize_notebook_name_and_partial_ingest_report():
    url = "https://notebooklm.google.com/notebook/764f19f7-2fbd-4ef8-afd3-17c7b1af7c57"
    assert lib.normalize_notebook_name("2026-12-14_新聞日報", url) == "notebooks/764f19f7-2fbd-4ef8-afd3-17c7b1af7c57"
    assert lib.normalize_notebook_name("notebooks/abc", None) == "notebooks/abc"

    results = [
        lib.BucketRunResult(
            spec=lib.BUCKET_SPECS[0],
            returncode=0,
            notebook_title="2026-12-14_新聞日報",
            articles=[_make_article("https://example.com/1")],
            errors=[],
        )
    ]
    merge = lib.merge_and_prepare(results)
    report = lib.build_issue_report(
        merge,
        notebook_name="notebooks/abc",
        notebook_url=None,
        notebook_verified=True,
        submitted_count=61,
        active_count=22,
        failed_count=0,
        missing_names=[f"src{i}" for i in range(39)],
    )
    assert "## ⚠️ 部分入庫" in report
    assert "完成" not in report.splitlines()[0]


def test_headline_bucket_filters_entertainment_and_sports():
    assert lib.is_off_topic_headline({"title": "婚外情踩周杰倫底線！昆凌賣房"})
    assert lib.is_off_topic_headline({"title": "Bengals outlast Chiefs, Heisman winner"})
    assert not lib.is_off_topic_headline({"title": "Fed holds rates steady"})

    off = _make_article("https://example.com/off")
    off["title"] = "NBA 季後賽戰績"
    on = _make_article("https://example.com/on")
    on["title"] = "央行宣布升息"
    results = [
        lib.BucketRunResult(
            spec=lib.BUCKET_SPECS[0],
            returncode=0,
            notebook_title="2026-12-14_新聞日報",
            articles=[off, on],
            errors=[],
        )
    ]
    merge = lib.merge_and_prepare(results)
    assert len(merge.sources) == 1
    assert merge.skipped_count == 1
