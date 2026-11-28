"""read：只能讀筆記根目錄底下的檔案。

以 GDRIVE_BIN 指向假的 gdrive 腳本跑完整 CLI，並檢查呼叫紀錄；不會連到 Google Drive。
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
INFO = {
    "INSIDE": {"name": "deep_note", "parents": ["SUB"]},
    "SUB": {"name": "R", "parents": ["ROOT"]},
    "ROOT": {"name": "notes", "parents": ["ABOVE"]},
    "ABOVE": {"name": "above", "parents": []},
    "OUTSIDE": {"name": "private_file", "parents": ["OTHER"]},
    "OTHER": {"name": "private_folder", "parents": []},
    "ORPHAN": {"name": "shared_with_me", "parents": []},
}
ROOT_LISTING = [{"id": "SUB", "name": "R", "mimeType": FOLDER}]
SUB_LISTING = [{"id": "LINKMD", "name": "pointer.md", "mimeType": SHORTCUT}]


def _run(tmp_path, *args, root_ls=json.dumps(ROOT_LISTING)):
    log = tmp_path / "calls.log"
    log.write_text("", encoding="utf-8")
    table = {**INFO, "LINKMD": {"name": "pointer.md", "mimeType": SHORTCUT, "parents": ["ROOT"]}}
    cases = "".join(f"    {k}) echo '{json.dumps(v)}' ;;\n" for k, v in table.items())
    fake = tmp_path / "gdrive"
    fake.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> "{log}"\n'
        'case "$1 $2" in\n'
        '  "readonly ls") if [ "$3" = "ROOT" ]; then\n'
        + (f"echo '{root_ls}'\n" if root_ls else "exit 1\n")
        + f"    else echo '{json.dumps(SUB_LISTING)}'; fi ;;\n"
        '  "readonly info") case "$3" in\n' + cases + "    *) exit 1 ;;\n  esac ;;\n"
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


def _content_calls(calls):
    return [c for c in calls if c.startswith(("readonly export", "readonly download"))]


@pytest.mark.parametrize("identifier", ["OUTSIDE", "ORPHAN", "ROOT"])
def test_read_by_id_refuses_file_outside_notes_root(tmp_path, identifier):
    res, calls = _run(tmp_path, "read", identifier)

    assert res.returncode == 1
    assert "不在筆記根目錄底下" in res.stderr
    assert "private_folder" not in res.stderr
    assert "body of" not in res.stdout
    assert not _content_calls(calls)


def test_outside_verdict_is_reported_even_when_listing_fails(tmp_path):
    res, calls = _run(tmp_path, "read", "OUTSIDE", root_ls="")

    assert res.returncode == 1
    assert "不在筆記根目錄底下" in res.stderr
    assert not _content_calls(calls)


def test_ancestor_walk_stops_at_notes_root(tmp_path):
    res, calls = _run(tmp_path, "read", "INSIDE")

    assert res.returncode == 0, res.stderr
    assert "body of INSIDE" in res.stdout
    assert not [c for c in calls if c.split()[:2] == ["readonly", "info"] and c.split()[2] in {"ROOT", "ABOVE"}]


def test_shortcut_listed_as_markdown_is_not_read(tmp_path):
    # 筆記資料夾內名稱像筆記的捷徑，目標可能在根目錄以外
    res, calls = _run(tmp_path, "read", "pointer.md")

    assert res.returncode == 1
    assert not _content_calls(calls)


# ---- 本機後端 ----

def _local(tmp_path):
    from notelib.local_backend import LocalStorageBackend

    root = tmp_path / "notes"
    (root / "R").mkdir(parents=True)
    (root / "R" / "inside.md").write_text("inside body", encoding="utf-8")
    outside = tmp_path / "private.md"
    outside.write_text("private body", encoding="utf-8")
    return LocalStorageBackend(root), root, outside


@pytest.mark.parametrize("via", ["absolute", "dotdot", "symlink_path"])
def test_local_read_refuses_file_outside_root(tmp_path, via):
    from notelib.base import StorageError

    backend, root, outside = _local(tmp_path)
    link = root / "R" / "linked.md"
    link.symlink_to(outside)
    identifier = {
        "absolute": str(outside),
        "dotdot": str(root / "R" / ".." / ".." / "private.md"),
        "symlink_path": str(link),
    }[via]

    with pytest.raises(StorageError, match="不在筆記根目錄底下"):
        backend.read(identifier)


def test_local_read_by_name_does_not_find_linked_file_outside_root(tmp_path):
    backend, root, outside = _local(tmp_path)
    (root / "R" / "linked.md").symlink_to(outside)

    assert backend.read("linked.md") is None


@pytest.mark.parametrize("by", ["path", "name"])
def test_local_read_inside_root_still_works(tmp_path, by):
    backend, root, _ = _local(tmp_path)
    identifier = str(root / "R" / "inside.md") if by == "path" else "inside"

    assert backend.read(identifier) == "inside body"


def test_local_list_and_search_skip_linked_file_outside_root(tmp_path):
    backend, root, outside = _local(tmp_path)
    (root / "R" / "linked.md").symlink_to(outside)

    assert [n["filename"] for n in backend.list_notes()] == ["inside.md"]
    assert backend.search("private") == []


def test_local_list_and_search_skip_linked_folder_outside_root(tmp_path):
    backend, root, outside = _local(tmp_path)
    external = tmp_path / "external"
    external.mkdir()
    (external / "other.md").write_text("private body", encoding="utf-8")
    (root / "Linked").symlink_to(external, target_is_directory=True)

    assert [n["filename"] for n in backend.list_notes()] == ["inside.md"]
    assert backend.list_notes("Linked") == []
    assert backend.search("private") == []


def test_local_repo_cannot_escape_root(tmp_path):
    backend, _, _ = _local(tmp_path)

    assert backend.list_notes("..") == []
    assert backend.search("private", "..") == []


def test_local_list_and_search_skip_linked_file_in_marked_folder(tmp_path):
    # 目標在根目錄底下，但位於 no open 資料夾
    backend, root, _ = _local(tmp_path)
    locked = root / "Finance no open"
    locked.mkdir()
    (locked / "secret.md").write_text("secret body", encoding="utf-8")
    (root / "R" / "shortcut.md").symlink_to(locked / "secret.md")

    assert [n["filename"] for n in backend.list_notes()] == ["inside.md"]
    assert backend.search("secret") == []


def test_local_linked_file_inside_root_is_still_listed(tmp_path):
    backend, root, _ = _local(tmp_path)
    (root / "R" / "alias.md").symlink_to(root / "R" / "inside.md")

    assert [n["filename"] for n in backend.list_notes()] == ["alias.md", "inside.md"]
