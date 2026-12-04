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


@pytest.mark.parametrize("render", [g.render_markdown, g.issue_body])
def test_full_list_marks_generate_content(render):
    text = render("2026-12-25", VISIBLE, GENERATE, g.compare(PREV, VISIBLE, GENERATE))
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


def _fake_api(monkeypatch, models):
    calls = []

    def request(url, **kwargs):
        calls.append(url)
        return 200, {"models": models}

    monkeypatch.setattr(g, "_request", request)
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    return calls


def test_main_only_calls_models_list(monkeypatch, tmp_path):
    calls = _fake_api(monkeypatch, [{"name": "models/a", "supportedGenerationMethods": ["generateContent"]}])
    monkeypatch.setattr(g, "ROOT", tmp_path)
    monkeypatch.setattr(g, "STATE_FILE", tmp_path / "data" / "state.json")
    monkeypatch.setattr(g, "RAW_DIR", tmp_path)
    monkeypatch.setenv("GITHUB_BODY_FILE", str(tmp_path / "body.md"))
    monkeypatch.setenv("GITHUB_COMMENT_FILE", str(tmp_path / "comment.md"))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert g.main(["--date", "2026-12-25"]) == 0
    assert calls and not any("generateContent" in url for url in calls)
    assert (tmp_path / "gemini-model-check-2026-12-25.md").is_file()
    assert (tmp_path / "body.md").is_file() and (tmp_path / "comment.md").is_file()


def test_dry_run_renders_without_writing_repo(monkeypatch, tmp_path):
    _fake_api(monkeypatch, [{"name": "models/a"}])
    monkeypatch.setattr(g, "STATE_FILE", tmp_path / "data" / "state.json")
    monkeypatch.setattr(g, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setenv("GITHUB_BODY_FILE", str(tmp_path / "body.md"))
    monkeypatch.delenv("GITHUB_COMMENT_FILE", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert g.main(["--dry-run"]) == 0
    assert (tmp_path / "body.md").is_file()
    assert not (tmp_path / "raw").exists() and not (tmp_path / "data").exists()


def test_empty_list_does_not_overwrite(monkeypatch):
    _fake_api(monkeypatch, [])
    with pytest.raises(RuntimeError):
        g.main(["--dry-run"])


def test_raw_path_does_not_overwrite(tmp_path):
    assert g.raw_path(tmp_path, "2026-11-25").name == "gemini-model-check-2026-11-25.md"
    (tmp_path / "gemini-model-check-2026-11-25.md").write_text("x")
    assert g.raw_path(tmp_path, "2026-11-25").name == "gemini-model-check-2026-11-25-2.md"
