"""單元測試：scripts/daily_news_graph_lib.py。"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path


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
    )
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


def test_partial_ingest_report():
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
