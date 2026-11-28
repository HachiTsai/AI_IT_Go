"""直接放在筆記根目錄的筆記：list、search、依名稱 read 的範圍一致。

以 GDRIVE_BIN 指向假的 gdrive 腳本跑完整 CLI，不會連到 Google Drive。
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
FOLDER = "application/vnd.google-apps.folder"
DOC = "application/vnd.google-apps.document"
LISTINGS = {
    "ROOT": [
        {"id": "SUB", "name": "R", "mimeType": FOLDER},
        {"id": "TOP", "name": "top_note", "mimeType": DOC},
        {"id": "PIC", "name": "photo.png", "mimeType": "image/png"},
    ],
    "SUB": [{"id": "INNER", "name": "inner_note", "mimeType": DOC}],
}


def _run(tmp_path, *args):
    log = tmp_path / "calls.log"
    log.write_text("", encoding="utf-8")
    cases = "".join(f"    {k}) echo '{json.dumps(v)}' ;;\n" for k, v in LISTINGS.items())
    fake = tmp_path / "gdrive"
    fake.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> "{log}"\n'
        'case "$1 $2" in\n'
        '  "readonly ls") case "$3" in\n' + cases + "  esac ;;\n"
        '  "readonly info") exit 1 ;;\n'
        '  "readonly export") echo "body of $3" > "$4" ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    env = {
        "GDRIVE_BIN": str(fake),
        "AGENT_STUDY_NOTES_FOLDER_ID": "ROOT",
        "HOME": str(tmp_path),
        "PATH": "/usr/bin:/bin",
    }
    res = subprocess.run([sys.executable, str(SCRIPTS / "note.py"), *args], capture_output=True, text=True, env=env)
    return res, log.read_text(encoding="utf-8").splitlines()


def test_list_includes_root_notes(tmp_path):
    res, calls = _run(tmp_path, "list")

    assert res.returncode == 0, res.stderr
    assert "[根目錄] top_note" in res.stdout
    assert "[R] inner_note" in res.stdout
    assert "photo.png" not in res.stdout
    assert calls.count("readonly ls ROOT --json") == 1


@pytest.mark.parametrize("identifier", ["top_note", "TOP_NOTE", "top_"], ids=["exact", "case", "partial"])
def test_read_root_note_by_name(tmp_path, identifier):
    res, _ = _run(tmp_path, "read", identifier)

    assert res.returncode == 0, res.stderr
    assert "body of TOP" in res.stdout


def test_repo_filter_excludes_root_notes(tmp_path):
    res, _ = _run(tmp_path, "list", "--repo", "R")

    assert "inner_note" in res.stdout
    assert "top_note" not in res.stdout


def test_search_still_lists_root_note_once(tmp_path):
    res, _ = _run(tmp_path, "search", "note")

    assert res.returncode == 0, res.stderr
    assert res.stdout.count("[根目錄] top_note") == 1
    assert res.stdout.count("[R] inner_note") == 1
