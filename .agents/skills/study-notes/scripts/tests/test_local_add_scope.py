"""本機後端 add：只能寫在筆記根目錄底下。只用暫存資料夾。"""

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from notelib.base import StorageError  # noqa: E402
from notelib.local_backend import LocalStorageBackend  # noqa: E402


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "outer" / "notes"
    external = tmp_path / "external"
    external.mkdir()
    return LocalStorageBackend(root), root, external


def _files(base):
    return sorted(str(p.relative_to(base)) for p in base.rglob("*") if p.is_file())


def test_add_refuses_dotdot_repo(env, tmp_path):
    backend, _, _ = env

    with pytest.raises(StorageError, match="不在筆記根目錄底下"):
        backend.add("..", "T", "x", "body", [])
    assert _files(tmp_path) == []


@pytest.mark.parametrize("target_exists", [True, False], ids=["linked-folder", "dangling-folder"])
def test_add_refuses_repo_folder_linked_outside(env, tmp_path, target_exists):
    backend, root, external = env
    target = external if target_exists else external / "missing"
    (root / "R").symlink_to(target, target_is_directory=True)

    with pytest.raises(StorageError, match="不在筆記根目錄底下"):
        backend.add("R", "T", "x", "body", [])
    assert _files(external) == []
    assert target.exists() == target_exists


@pytest.mark.parametrize("target_exists", [True, False], ids=["overwrite", "create"])
def test_add_refuses_note_file_linked_outside(env, target_exists):
    backend, root, external = env
    target = external / "private.md"
    if target_exists:
        target.write_text("original", encoding="utf-8")
    (root / "R").mkdir()
    (root / "R" / "T_x.md").symlink_to(target)

    with pytest.raises(StorageError, match="不在筆記根目錄底下"):
        backend.add("R", "T", "x", "body", [])
    assert target.exists() == target_exists
    if target_exists:
        assert target.read_text(encoding="utf-8") == "original"


@pytest.mark.parametrize("link", ["folder", "file"])
def test_add_refuses_link_into_marked_folder(env, link):
    # 目標在根目錄底下，但位於 no open 資料夾
    backend, root, _ = env
    locked = root / "Finance no open"
    locked.mkdir()
    if link == "folder":
        (root / "R").symlink_to(locked, target_is_directory=True)
    else:
        (root / "R").mkdir()
        (root / "R" / "T_x.md").symlink_to(locked / "T_x.md")

    with pytest.raises(StorageError, match="no open"):
        backend.add("R", "T", "x", "body", [])
    assert _files(locked) == []


@pytest.mark.parametrize("repo", ["R", "linked_inside"])
def test_add_inside_root_still_works(env, repo):
    backend, root, _ = env
    (root / "real").mkdir()
    (root / "linked_inside").symlink_to(root / "real", target_is_directory=True)

    _, path = backend.add(repo, "T", "x", "body", [])

    assert "body" in Path(path).read_text(encoding="utf-8")
    assert backend.list_notes(repo)[0]["filename"] == "T_x.md"
