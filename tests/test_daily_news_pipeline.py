"""單元測試：scripts/notebooklm_client.py 與 scripts/daily_news_pipeline.py。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import daily_news_graph_lib as lib  # noqa: E402
import daily_news_pipeline as pipeline  # noqa: E402
import notebooklm_client as nlm  # noqa: E402

# ── client ──────────────────────────────────────────────────────────────


def _client(handler) -> nlm.NotebookLMClient:
    return nlm.NotebookLMClient(
        project_id="test-project",
        token_provider=lambda: "test-token",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def _result(structured: dict, **extra) -> httpx.Response:
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": structured, **extra}})


def test_create_notebook_sends_auth_and_returns_resource_name():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return _result({"name": "notebooks/abc", "displayName": "t"})

    assert _client(handler).create_notebook("t") == "notebooks/abc"
    assert seen["headers"]["authorization"] == "Bearer test-token"
    assert seen["headers"]["x-goog-user-project"] == "test-project"
    assert seen["body"]["params"] == {"name": "create_notebook", "arguments": {"notebook": {"displayName": "t"}}}


def test_create_notebook_rejects_a_title_in_place_of_resource_name():
    with pytest.raises(nlm.NotebookLMError):
        _client(lambda r: _result({"name": "2026-12-14_新聞日報"})).create_notebook("t")


@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (_result({}, isError=True, content=[{"type": "text", "text": "secret-project-123 denied"}]), "rejected"),
        (httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "secret-project-123"}}), "rejected"),
        (httpx.Response(400, text="secret-project-123"), "rejected"),
        (httpx.Response(429, text="secret-project-123"), "rate_limited"),
        (_result({}, isError=True, content=[{"type": "text", "text": "RESOURCE_EXHAUSTED"}]), "rate_limited"),
        (_result({}, isError=True, content=[{"type": "text", "text": "Resource has been exhausted (e.g. check quota)."}]), "rate_limited"),
        (httpx.Response(503, text="secret-project-123"), "ambiguous"),
        (httpx.Response(200, text="not json secret-project-123"), "ambiguous"),
    ],
)
def test_failures_are_classified_and_messages_are_sanitized(response, kind):
    with pytest.raises(nlm.NotebookLMError) as info:
        _client(lambda r: response).create_source("notebooks/abc", {"displayName": "a"})
    assert info.value.kind == kind
    assert "secret-project-123" not in str(info.value)


def test_timeout_is_ambiguous():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(nlm.NotebookLMError) as info:
        _client(handler).create_source("notebooks/abc", {"displayName": "a"})
    assert info.value.kind == "ambiguous"


def test_list_sources_reads_every_page():
    def handler(request):
        args = json.loads(request.content)["params"]["arguments"]
        if "pageToken" not in args:
            return _result({"sources": [{"name": "s1"}], "nextPageToken": "p2"})
        return _result({"sources": [{"name": "s2"}]})

    assert [s["name"] for s in _client(handler).list_sources("notebooks/abc")] == ["s1", "s2"]


def test_missing_project_id_fails_without_default(monkeypatch):
    monkeypatch.delenv("GEMINI_NOTEBOOK_PROJECT_ID", raising=False)
    with pytest.raises(nlm.NotebookLMError):
        nlm.NotebookLMClient.from_environment()


# ── pipeline ────────────────────────────────────────────────────────────


class FakeNotebookLM:
    """記憶體版 NotebookLM。`faults[displayName]` 依序指定每次匯入的失敗方式。"""

    def __init__(self, faults=None, create_error=None, list_error=None):
        self.faults = faults or {}
        self.create_error = create_error
        self.list_error = list_error
        self.sources: list[dict] = []
        self.create_notebook_calls = 0
        self.create_source_calls: list[str] = []

    def create_notebook(self, title):
        self.create_notebook_calls += 1
        if self.create_error:
            raise self.create_error
        self.title = title
        return "notebooks/abc"

    def create_source(self, parent, source):
        name = source["displayName"]
        self.create_source_calls.append(name)
        fault = self.faults.get(name, []).pop(0) if self.faults.get(name) else None
        if fault is None or fault == "written_but_timeout":
            resource = f"{parent}/sources/{len(self.sources)}"
            self.sources.append({"name": resource, "displayName": name, "state": "ACTIVE"})
            if fault is None:
                return resource
            raise nlm.NotebookLMError("timeout", kind="ambiguous")
        raise nlm.NotebookLMError(fault, kind=fault)

    def list_sources(self, parent):
        if self.list_error:
            raise self.list_error
        return list(self.sources)

    def list_notebooks(self):
        return [{"name": "notebooks/abc", "displayName": self.title}]


def _merge(*names: str) -> lib.MergeResult:
    return lib.MergeResult(
        notebook_title="2026-12-15_新聞日報",
        sources=[{"displayName": n, "textContent": {"content": "c"}, "mimeType": "text/plain"} for n in names],
        raw_article_count=len(names),
        deduped_count=0,
        skipped_count=0,
        failed_buckets=[],
        bucket_stats=[],
        error_summary={"total_429": 0, "reuters_articles": 0, "reuters_errors_count": 0, "sample_errors": []},
    )


def _ingest(client, merge):
    return pipeline.ingest(client, merge, sleep=lambda s: None)


def test_happy_path_creates_one_notebook_and_verifies_every_source():
    client = FakeNotebookLM()
    outcome = _ingest(client, _merge("a", "b"))
    assert outcome.ok
    assert client.create_notebook_calls == 1
    assert client.create_source_calls == ["a", "b"]
    assert (outcome.active_count, outcome.missing_names) == (2, [])
    assert "✅" in outcome.report and "`notebooks/abc`" in outcome.report


def test_rate_limited_import_is_retried():
    client = FakeNotebookLM(faults={"a": ["rate_limited", "rate_limited"]})
    assert _ingest(client, _merge("a")).ok
    assert client.create_source_calls == ["a", "a", "a"]


def test_ambiguous_failure_that_was_written_is_not_resent():
    client = FakeNotebookLM(faults={"a": ["written_but_timeout"]})
    outcome = _ingest(client, _merge("a"))
    assert outcome.ok and client.create_source_calls == ["a"]
    assert len(client.sources) == 1


def test_ambiguous_failure_that_was_not_written_is_resent_once():
    client = FakeNotebookLM(faults={"a": ["ambiguous", "ambiguous", "ambiguous"]})
    outcome = _ingest(client, _merge("a", "b"))
    assert client.create_source_calls == ["a", "b", "a"]
    assert outcome.missing_names == ["a"]


def test_rejected_import_is_not_resent_and_is_reported():
    client = FakeNotebookLM(faults={"a": ["rejected"]})
    outcome = _ingest(client, _merge("a", "b", "c"))
    assert client.create_source_calls == ["a", "b", "c"]
    assert outcome.missing_names == ["a"]
    assert "[匯入]" in outcome.report


def test_duplicate_display_names_are_counted_separately():
    client = FakeNotebookLM(faults={"a": [None, "rejected"]})
    assert _ingest(client, _merge("a", "a")).missing_names == ["a"]


def test_failed_notebook_creation_is_not_retried_and_imports_nothing():
    client = FakeNotebookLM(create_error=nlm.NotebookLMError("timeout", kind="ambiguous"))
    outcome = _ingest(client, _merge("a"))
    assert not outcome.ok
    assert client.create_notebook_calls == 1 and client.create_source_calls == []
    assert "❌" in outcome.report


def test_unreadable_source_list_reports_failure_and_never_resends():
    client = FakeNotebookLM(faults={"a": ["ambiguous"]}, list_error=nlm.NotebookLMError("HTTP 503", kind="ambiguous"))
    outcome = _ingest(client, _merge("a"))
    assert not outcome.ok and client.create_source_calls == ["a"]
    assert "❌" in outcome.report


def test_partial_ingest_is_not_ok():
    client = FakeNotebookLM(faults={n: ["rejected"] for n in "abc"})
    outcome = _ingest(client, _merge(*"abcdefgh"))
    assert not outcome.ok
    assert "⚠️ 部分入庫" in outcome.report


def test_imports_stay_under_the_per_minute_quota():
    waits: list[float] = []
    client = FakeNotebookLM()
    pipeline.ingest(client, _merge(*"abcde"), sleep=waits.append)
    assert len(waits) == 5 and min(waits) >= 60 / 20


def test_quota_backoff_outlasts_the_one_minute_window():
    waits: list[float] = []
    client = FakeNotebookLM(faults={"a": ["rate_limited"] * 4})
    outcome = pipeline.ingest(client, _merge("a"), sleep=waits.append)
    assert outcome.ok and sum(waits) >= 60


def test_partial_report_compares_missing_with_expected_not_submitted():
    client = FakeNotebookLM(faults={n: ["rejected"] for n in "abcdef"})
    assert "預期 8 筆中有 6 筆" in _ingest(client, _merge(*"abcdefgh")).report
