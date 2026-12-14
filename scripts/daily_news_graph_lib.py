"""每日台美四分桶新聞 Graph Workflow 的確定性核心模組。

負責：
1. 定義四分桶（7 道）抓取任務與並行執行
2. 合併、依 resolved_url 去重與單桶失敗降級
3. 組裝 NotebookLM create_source payload 並分批寫入暫存檔
4. 統計 429 / Reuters 缺漏與產出 Issue #41 回報 Markdown
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
DEFAULT_CHUNK_SIZE = 4
DEFAULT_MAX_CHUNK_BYTES = 32_000  # 遠低於 read_file 46,080 bytes 上限，避免匯入節點截斷
TARGET_ARTICLE_COUNT = 50
MAX_CONCURRENT_BUCKETS = 4  # 同時抓取的分桶數上限，降低對 Google News 的瞬間請求量（429）

# 頭條桶不帶關鍵字，常混入娛樂與體育；命中這些關鍵字的頭條不納入財經科技日報
HEADLINE_EXCLUDE_KEYWORDS: tuple[str, ...] = (
    "藝人", "明星", "演唱會", "八卦", "外遇", "婚外情", "離婚", "戀情", "豪宅", "網紅",
    "NBA", "MLB", "NFL", "NHL", "世界盃", "奧運", "棒球", "籃球", "足球", "賽事", "戰績",
    "Heisman", "fantasy football", "touchdown", "playoff", "quarterback",
    "celebrity", "Grammy", "Oscars", "box office", "horoscope",
)


def is_off_topic_headline(article: dict[str, Any]) -> bool:
    """判斷頭條是否為娛樂／體育等與財經科技無關的新聞（比對標題，不分大小寫）。"""
    title = str(article.get("title") or "").lower()
    return any(k.lower() in title for k in HEADLINE_EXCLUDE_KEYWORDS)


@dataclass(frozen=True)
class BucketSpec:
    """單一新聞分桶抓取規格。"""

    label: str
    bucket_tag: str
    region: str
    hours: int
    limit: int = 8
    query: str | None = None
    max_chars: int = 6000

    def build_command(self, script_path: str = "scripts/google_news_digest.py") -> list[str]:
        cmd = [
            "uv",
            "run",
            "python",
            script_path,
            "-r",
            self.region,
            "--hours",
            str(self.hours),
            "-n",
            str(self.limit),
            "--prefer-text",
            "--max-chars",
            str(self.max_chars),
            "-f",
            "json",
        ]
        if self.query:
            cmd.extend(["-q", self.query])
        return cmd


BUCKET_SPECS: tuple[BucketSpec, ...] = (
    BucketSpec(
        label="桶1 頭條 (TW,US)",
        bucket_tag="頭條",
        region="TW,US",
        hours=24,
        limit=3,
    ),
    BucketSpec(
        label="桶2 政策 (TW)",
        bucket_tag="政策",
        region="TW",
        hours=48,
        query='"央行" OR "金管會" OR "經濟部" OR "國發會" OR "關稅" OR "補貼" OR "新制"',
    ),
    BucketSpec(
        label="桶2 政策 (US)",
        bucket_tag="政策",
        region="US",
        hours=48,
        query='"Fed" OR "Federal Reserve" OR "Treasury" OR "White House" OR "tariff" OR "SEC" OR "regulation"',
    ),
    BucketSpec(
        label="桶3 總經 (TW)",
        bucket_tag="總經",
        region="TW",
        hours=48,
        query='"CPI" OR "GDP" OR "PMI" OR "景氣燈號" OR "出口" OR "通膨" OR "利率"',
    ),
    BucketSpec(
        label="桶3 總經 (US)",
        bucket_tag="總經",
        region="US",
        hours=48,
        query='"CPI" OR "PCE" OR "GDP" OR "nonfarm payrolls" OR "unemployment" OR "inflation" OR "rate cut"',
    ),
    BucketSpec(
        label="桶4 產業 (TW)",
        bucket_tag="產業",
        region="TW",
        hours=24,
        query='"AI" OR "半導體" OR "台積電" OR "法說會" OR "財報" OR "比特幣"',
    ),
    BucketSpec(
        label="桶4 產業 (US)",
        bucket_tag="產業",
        region="US",
        hours=24,
        query='"AI" OR "semiconductor" OR "Nvidia" OR "earnings" OR "Bitcoin" OR "crypto"',
    ),
    BucketSpec(
        label="桶5 前瞻 (TW)",
        bucket_tag="前瞻",
        region="TW",
        hours=72,
        limit=3,
        query='"下週" AND ("台股" OR "美股") AND ("焦點" OR "行事曆" OR "大事")',
    ),
    BucketSpec(
        label="桶5 前瞻 (US)",
        bucket_tag="前瞻",
        region="US",
        hours=72,
        limit=4,
        query='"week ahead" AND ("stocks" OR "markets" OR "Fed")',
    ),
    BucketSpec(
        label="桶6 AI資料中心 (US)",
        bucket_tag="AI資料中心",
        region="US",
        hours=48,
        limit=3,
        query='"data center" AND ("AI") AND ("power" OR "grid" OR "moratorium" OR "permit" OR "White House" OR "Congress")',
    ),
)


@dataclass
class BucketRunResult:
    """單一分桶執行結果。"""

    spec: BucketSpec
    returncode: int
    notebook_title: str | None = None
    articles: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and len(self.articles) > 0


@dataclass
class MergeResult:
    """合併、去重與統計後的狀態物件。"""

    notebook_title: str
    sources: list[dict[str, Any]]
    raw_article_count: int
    deduped_count: int
    skipped_count: int
    failed_buckets: list[dict[str, Any]]
    bucket_stats: list[dict[str, Any]]
    error_summary: dict[str, Any]


async def run_bucket_subprocess(
    spec: BucketSpec,
    cwd: Path,
    timeout_seconds: int = 240,
) -> BucketRunResult:
    """以非同步子程序執行單一分桶的 google_news_digest.py。"""
    cmd = spec.build_command()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(), timeout=timeout_seconds
        )
    except TimeoutError:
        proc.kill()
        await proc.communicate()
        return BucketRunResult(
            spec=spec,
            returncode=124,
            errors=[f"timeout after {timeout_seconds}s"],
        )
    except Exception as exc:  # pragma: no cover - defensive
        return BucketRunResult(
            spec=spec,
            returncode=1,
            errors=[f"subprocess error: {exc}"],
        )

    stdout = stdout_b.decode("utf-8", errors="replace").strip()
    stderr = stderr_b.decode("utf-8", errors="replace").strip()

    if proc.returncode != 0:
        err_msg = stderr.splitlines()[-1] if stderr else f"exit code {proc.returncode}"
        return BucketRunResult(
            spec=spec,
            returncode=proc.returncode or 1,
            errors=[err_msg],
            stderr=stderr,
        )

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return BucketRunResult(
            spec=spec,
            returncode=1,
            errors=[f"invalid JSON output: {exc}"],
            stderr=stderr,
        )

    articles = data.get("articles") or []
    errors = [str(e) for e in (data.get("errors") or [])]
    return BucketRunResult(
        spec=spec,
        returncode=0,
        notebook_title=data.get("notebook_title"),
        articles=articles,
        errors=errors,
        stderr=stderr,
    )


async def fetch_all_buckets(
    cwd: Path,
    specs: tuple[BucketSpec, ...] = BUCKET_SPECS,
    timeout_seconds: int = 240,
) -> list[BucketRunResult]:
    """並行執行所有分桶抓取（Fan-out / Fan-in）。"""
    sem = asyncio.Semaphore(MAX_CONCURRENT_BUCKETS)

    async def _limited(spec: BucketSpec) -> BucketRunResult:
        async with sem:
            return await run_bucket_subprocess(spec, cwd=cwd, timeout_seconds=timeout_seconds)

    tasks = [_limited(spec) for spec in specs]
    return list(await asyncio.gather(*tasks))


def build_source_payload(article: dict[str, Any], bucket_tag: str) -> dict[str, Any] | None:
    """依 SKILL.md 步驟 4 規則將單篇文章轉為 create_source 的 source 物件。"""
    delivery = article.get("delivery")
    resolved_url = (article.get("resolved_url") or "").strip()
    resolve_ok = bool(article.get("resolve_ok"))
    title = (article.get("title") or "Untitled").strip()
    source_name = (article.get("source") or "Unknown").strip()
    region = (article.get("region") or "").strip() or "UNKNOWN"
    published_at = (article.get("published_at") or "").strip()
    excerpt = (article.get("excerpt") or "").strip()

    display_name = f"[{bucket_tag}-{region}] {title} - {source_name}"

    if delivery == "text" and excerpt:
        content = (
            f"標題：{title}\n"
            f"媒體：{source_name}\n"
            f"地區：{region}\n"
            f"時間：{published_at}\n"
            f"來源網址：{resolved_url}\n\n"
            f"{excerpt}"
        )
        return {
            "displayName": display_name,
            "mimeType": "text/plain",
            "textContent": {"content": content},
        }

    if delivery == "url" and resolve_ok and resolved_url:
        return {
            "displayName": display_name,
            "webContent": {"url": resolved_url},
        }

    return None


def _is_reuters_text(text: str) -> bool:
    return "reuters" in text.lower() or "路透" in text


def merge_and_prepare(
    results: list[BucketRunResult],
    now: datetime | None = None,
) -> MergeResult:
    """依分桶順序合併、以 resolved_url 去重並產生來源 payload 與錯誤摘要。"""
    current_dt = now or datetime.now(TAIPEI_TZ)
    notebook_title = next(
        (r.notebook_title for r in results if r.notebook_title),
        f"{current_dt.strftime('%Y-%m-%d')}_新聞日報",
    )

    seen_urls: set[str] = set()
    sources: list[dict[str, Any]] = []
    failed_buckets: list[dict[str, Any]] = []
    bucket_stats: list[dict[str, Any]] = []

    raw_article_count = 0
    deduped_count = 0
    skipped_count = 0
    reuters_articles = 0
    reuters_errors: list[str] = []
    rate_limit_429_by_bucket: dict[str, int] = {}
    sample_errors: list[str] = []

    for res in results:
        err_429 = sum(1 for e in res.errors if "429" in e)
        if err_429 > 0:
            rate_limit_429_by_bucket[res.spec.label] = err_429

        for err in res.errors:
            if _is_reuters_text(err):
                reuters_errors.append(f"[{res.spec.label}] {err}")
            if len(sample_errors) < 8:
                sample_errors.append(f"[{res.spec.label}] {err}")

        if not res.ok:
            failed_buckets.append(
                {
                    "label": res.spec.label,
                    "returncode": res.returncode,
                    "errors": res.errors[:5],
                }
            )
            bucket_stats.append(
                {
                    "label": res.spec.label,
                    "fetched": len(res.articles),
                    "accepted": 0,
                    "errors": len(res.errors),
                    "status": "FAILED",
                }
            )
            continue

        accepted_in_bucket = 0
        for article in res.articles:
            raw_article_count += 1
            if res.spec.bucket_tag == "頭條" and is_off_topic_headline(article):
                skipped_count += 1
                continue
            url = (article.get("resolved_url") or "").strip()
            if url:
                if url in seen_urls:
                    deduped_count += 1
                    continue
                seen_urls.add(url)

            payload = build_source_payload(article, res.spec.bucket_tag)
            if payload is None:
                skipped_count += 1
                continue

            if _is_reuters_text(
                f"{article.get('source', '')} {article.get('resolved_url', '')}"
            ):
                reuters_articles += 1

            sources.append(payload)
            accepted_in_bucket += 1

        bucket_stats.append(
            {
                "label": res.spec.label,
                "fetched": len(res.articles),
                "accepted": accepted_in_bucket,
                "errors": len(res.errors),
                "status": "OK",
            }
        )

    error_summary = {
        "total_429": sum(rate_limit_429_by_bucket.values()),
        "rate_limit_429_by_bucket": rate_limit_429_by_bucket,
        "reuters_articles": reuters_articles,
        "reuters_errors_count": len(reuters_errors),
        "reuters_errors_sample": reuters_errors[:3],
        "sample_errors": sample_errors,
    }

    return MergeResult(
        notebook_title=notebook_title,
        sources=sources,
        raw_article_count=raw_article_count,
        deduped_count=deduped_count,
        skipped_count=skipped_count,
        failed_buckets=failed_buckets,
        bucket_stats=bucket_stats,
        error_summary=error_summary,
    )


def write_source_chunks(
    sources: list[dict[str, Any]],
    out_dir: Path,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    max_bytes: int = DEFAULT_MAX_CHUNK_BYTES,
) -> list[Path]:
    """將待匯入來源依筆數與 UTF-8 位元組上限切分為小批次 JSON 檔，避免 read_file 截斷。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    chunk_paths: list[Path] = []
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")

    def _dump_compact(items: list[dict[str, Any]]) -> str:
        return json.dumps(items, ensure_ascii=False, separators=(",", ":"))

    current_batch: list[dict[str, Any]] = []
    chunk_idx = 0

    def _flush() -> None:
        nonlocal chunk_idx, current_batch
        if not current_batch:
            return
        chunk_idx += 1
        chunk_file = out_dir / f"chunk_{chunk_idx:02d}.json"
        chunk_file.write_text(_dump_compact(current_batch), encoding="utf-8")
        chunk_paths.append(chunk_file)
        current_batch = []

    for src in sources:
        candidate = [*current_batch, src]
        candidate_bytes = len(_dump_compact(candidate).encode("utf-8"))
        if current_batch and (
            len(candidate) > chunk_size or candidate_bytes > max_bytes
        ):
            _flush()
        current_batch.append(src)

    _flush()
    return chunk_paths


@dataclass
class SourceReconciliation:
    """以 list_sources 回傳的 displayName 清單為準的確定性入庫對帳結果。"""

    expected_count: int
    active_count: int
    failed_count: int
    processing_count: int
    missing_sources: list[dict[str, Any]] = field(default_factory=list)
    missing_names: list[str] = field(default_factory=list)


def reconcile_sources(
    expected_sources: list[dict[str, Any]],
    *,
    active_names: list[str],
    failed_names: list[str],
    processing_names: list[str],
) -> SourceReconciliation:
    """依 displayName 比對預期與實際入庫清單，避免匯入 Agent 自報數字失真。"""
    norm_active = [n.strip() for n in active_names if n and n.strip()]
    norm_failed = [n.strip() for n in failed_names if n and n.strip()]
    norm_processing = [n.strip() for n in processing_names if n and n.strip()]
    seen_names = set(norm_active) | set(norm_failed) | set(norm_processing)

    missing_sources: list[dict[str, Any]] = []
    missing_names: list[str] = []
    for src in expected_sources:
        name = str(src.get("displayName") or "").strip()
        if name and name not in seen_names:
            missing_sources.append(src)
            missing_names.append(name)

    return SourceReconciliation(
        expected_count=len(expected_sources),
        active_count=len(norm_active),
        failed_count=len(norm_failed),
        processing_count=len(norm_processing),
        missing_sources=missing_sources,
        missing_names=missing_names,
    )


PARTIAL_INGEST_MISSING_RATIO = 0.1


def normalize_notebook_name(name: str | None, url: str | None) -> str | None:
    """確保資源 ID 為 `notebooks/<id>`；回傳值若是筆記本標題，改由 NotebookLM 連結推導。"""
    raw = (name or "").strip()
    if raw.startswith("notebooks/"):
        return raw
    match = re.search(r"/notebook/([0-9A-Za-z-]+)", url or "")
    if match:
        return f"notebooks/{match.group(1)}"
    return raw or None


def format_elapsed(seconds: float) -> str:
    """將耗時秒數格式化為易讀字串。"""
    sec = max(0.0, float(seconds))
    if sec < 60:
        return f"{sec:.1f} 秒"
    minutes, rem = divmod(sec, 60)
    return f"{int(minutes)} 分 {rem:.1f} 秒（{sec:.1f} 秒）"


def build_issue_report(
    merge: MergeResult,
    *,
    notebook_name: str | None,
    notebook_url: str | None,
    notebook_verified: bool,
    submitted_count: int,
    active_count: int,
    failed_count: int,
    processing_count: int = 0,
    failure_reason: str | None = None,
    backfill_note: str | None = None,
    import_errors: list[str] | None = None,
    elapsed_seconds: float | None = None,
    missing_names: list[str] | None = None,
    retry_submitted_count: int = 0,
) -> str:
    """產出符合 SKILL.md 步驟 6 規範的 Issue #41 回報 Markdown。"""
    verified_ok = (
        failure_reason is None
        and notebook_verified
        and bool(notebook_name)
        and active_count > 0
    )

    missing_count = len(missing_names or [])
    partial = verified_ok and missing_count > max(
        1, int(submitted_count * PARTIAL_INGEST_MISSING_RATIO)
    )

    lines: list[str] = []
    if partial:
        lines.append(f"## ⚠️ 部分入庫：{merge.notebook_title}")
        lines.append("")
        lines.append(
            f"- **入庫驗收**：⚠️ 僅 `ACTIVE = {active_count}`，預期 {len(merge.sources)} 筆中有 {missing_count} 筆"
            f"未出現在 `list_sources`（超過 {int(PARTIAL_INGEST_MISSING_RATIO * 100)}%，視為部分入庫，需人工確認）"
        )
    elif verified_ok:
        target_status = (
            f"達標（≥ {TARGET_ARTICLE_COUNT} 則）"
            if active_count >= TARGET_ARTICLE_COUNT
            else f"未達 {TARGET_ARTICLE_COUNT} 則目標"
        )
        lines.append(f"## ✅ 每日台美新聞日報入庫完成：{merge.notebook_title}")
        lines.append("")
        lines.append(
            f"- **入庫驗收**：已於 `list_notebooks` 確認存在且 `ACTIVE = {active_count} > 0`（{target_status}）"
        )
    else:
        reason = failure_reason or (
            "list_notebooks 未找到當天筆記本"
            if not notebook_verified
            else "ACTIVE 來源數為 0"
        )
        lines.append(f"## ❌ 未成功入庫：{merge.notebook_title}")
        lines.append("")
        lines.append(f"- **入庫驗收**：❌ 未成功入庫（原因：{reason}）")

    if backfill_note:
        lines.append(f"- **補跑註記**：{backfill_note}")

    lines.append(f"- **筆記本名稱**：`{merge.notebook_title}`")
    if notebook_name:
        lines.append(f"- **資源 ID**：`{notebook_name}`")
    if notebook_url:
        lines.append(f"- **NotebookLM 連結**：{notebook_url}")
    retry_part = f"，含補送 {retry_submitted_count} 筆" if retry_submitted_count > 0 else ""
    lines.append(
        f"- **來源統計**：預期 {len(merge.sources)} 筆 / 送出 {submitted_count} 筆{retry_part}（合併前 {merge.raw_article_count} 筆，去重 {merge.deduped_count} 筆，略過 {merge.skipped_count} 筆）"
    )
    lines.append(
        f"- **最終狀態**：`ACTIVE`: {active_count} / `FAILED`: {failed_count} / `PROCESSING`: {processing_count}"
    )
    if missing_names:
        sample_missing = "、".join(f"`{n}`" for n in missing_names[:3])
        extra = f" 等共 {len(missing_names)} 筆" if len(missing_names) > 3 else ""
        lines.append(
            f"- **對帳漏入庫**：⚠️ {len(missing_names)} 筆未出現在 `list_sources`（{sample_missing}{extra}）"
        )
    if elapsed_seconds is not None:
        lines.append(f"- **總耗時**：{format_elapsed(elapsed_seconds)}")

    lines.append("")
    lines.append("### 分桶結果")
    for stat in merge.bucket_stats:
        lines.append(
            f"- {stat['label']}：{stat['status']}（抓取 {stat['fetched']} / 採用 {stat['accepted']} / errors {stat['errors']}）"
        )

    err = merge.error_summary
    lines.append("")
    lines.append("### Errors 摘要")
    if err["total_429"] > 0:
        detail_429 = ", ".join(
            f"{k}: {v}" for k, v in err["rate_limit_429_by_bucket"].items()
        )
        lines.append(f"- **429 限流**：共 {err['total_429']} 筆（{detail_429}）")
    else:
        lines.append("- **429 限流**：無")

    lines.append(
        f"- **Reuters 檢核**：實得 {err['reuters_articles']} 筆；errors 出現 Reuters {err['reuters_errors_count']} 筆"
    )

    if merge.failed_buckets:
        failed_names = "、".join(b["label"] for b in merge.failed_buckets)
        lines.append(f"- **失敗分桶**：{failed_names}")
    else:
        lines.append("- **失敗分桶**：無")

    combined_samples = list(err["sample_errors"])
    if import_errors:
        combined_samples.extend(f"[匯入] {e}" for e in import_errors[:5])

    if combined_samples:
        lines.append("- **代表性錯誤（前幾筆）**：")
        for item in combined_samples[:8]:
            lines.append(f"  - `{item}`")

    return "\n".join(lines) + "\n"
