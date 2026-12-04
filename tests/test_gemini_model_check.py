import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import gemini_model_check as g  # noqa: E402

PREV = {"date": "2026-11-25", "visible": ["old", "keep"], "generate": ["keep"]}
VISIBLE, GENERATE = ["embed", "keep", "new"], ["keep", "new"]


def test_compare_added_removed():
    diff = g.compare(PREV, VISIBLE, GENERATE)
    assert diff["added"] == ["embed", "new"] and diff["removed"] == ["old"]
    assert diff["prev_visible_count"] == 2 and diff["prev_generate_count"] == 1


def test_compare_without_previous():
    diff = g.compare({}, ["a"], ["a"])
    assert diff["added"] == [] and diff["removed"] == []


def test_full_list_marks_generate_content():
    text = g.issue_body("2026-12-25", VISIBLE, GENERATE, g.compare(PREV, VISIBLE, GENERATE))
    assert "| `embed` | — |" in text and "| `new` | 支援 |" in text
    assert "沒有實際呼叫任何模型" in text
    assert "新增可見：`embed`、`new`" in text and "不再出現：`old`" in text


def test_issue_body_is_marked_generated_and_shows_changes_first():
    body = g.issue_body("2026-12-25", VISIBLE, GENERATE, g.compare(PREV, VISIBLE, GENERATE))
    assert "手動修改會被覆蓋" in body and "2026-12-25" in body
    assert body.index("新增可見") < body.index("| `embed` |")


def test_issue_comment_is_summary_only():
    comment = g.issue_comment("2026-12-25", VISIBLE, GENERATE, g.compare(PREV, VISIBLE, GENERATE))
    assert "可見 3 個" in comment and "2 個支援 generateContent" in comment
    assert "新增可見：embed, new" in comment and "| `keep`" not in comment


def test_parse_previous_round_trips_issue_body():
    body = g.issue_body("2026-12-25", VISIBLE, GENERATE, g.compare(PREV, VISIBLE, GENERATE))
    expected = {"date": "2026-12-25", "visible": VISIBLE, "generate": GENERATE}
    assert g.parse_previous(body) == expected
    assert g.parse_previous(body.replace("\n", "\r\n")) == expected


def test_parse_previous_without_list():
    assert g.parse_previous("首次內容建立中") == {}


def _fake_api(monkeypatch, models):
    calls = []

    def request(url, **kwargs):
        calls.append(url)
        return 200, {"models": models}

    monkeypatch.setattr(g, "_request", request)
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    for env in ("PREVIOUS_BODY_FILE", "GITHUB_BODY_FILE", "GITHUB_COMMENT_FILE", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(env, raising=False)
    return calls


def test_main_compares_with_previous_body(monkeypatch, tmp_path):
    calls = _fake_api(monkeypatch, [{"name": "models/a", "supportedGenerationMethods": ["generateContent"]}])
    previous = tmp_path / "previous.md"
    previous.write_text(g.issue_body("2026-11-25", ["old"], [], g.compare({}, ["old"], [])), encoding="utf-8")
    monkeypatch.setenv("PREVIOUS_BODY_FILE", str(previous))
    monkeypatch.setenv("GITHUB_BODY_FILE", str(tmp_path / "body.md"))
    monkeypatch.setenv("GITHUB_COMMENT_FILE", str(tmp_path / "comment.md"))
    assert g.main(["--date", "2026-12-25"]) == 0
    assert calls and not any("generateContent" in url for url in calls)
    assert "與 2026-11-25 紀錄比較" in (tmp_path / "body.md").read_text(encoding="utf-8")
    comment = (tmp_path / "comment.md").read_text(encoding="utf-8")
    assert "新增可見：a" in comment and "不再出現：old" in comment


def test_empty_list_does_not_overwrite(monkeypatch):
    _fake_api(monkeypatch, [])
    with pytest.raises(RuntimeError):
        g.main([])
