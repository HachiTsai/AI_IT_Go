"""本機 Markdown 後端：不需任何雲端依賴，是 gdrive CLI 不在時的退路。"""

import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .base import OutsideNotesError, StorageBackend
from .common import (
    ensure_file_allowed,
    ensure_folder_allowed,
    format_note,
    is_no_open,
    note_stem,
    sanitize_filename,
)


class LocalStorageBackend(StorageBackend):
    def __init__(self, root_dir: Path):
        for part in root_dir.resolve().parts:
            ensure_folder_allowed(part)
        self.root_dir = root_dir
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def _under_root(self, resolved: Path) -> bool:
        return resolved.is_relative_to(self.root_dir.resolve())

    def _resolve_inside(self, path: Path, refused: str) -> Path:
        """回傳解析符號連結與 `..` 之後的實際位置；在根目錄以外或 no open 資料夾內就拒絕。"""
        resolved = path.resolve()
        for part in resolved.parts[:-1]:
            ensure_folder_allowed(part)
        if resolved.exists() and resolved.is_file():
            ensure_file_allowed(resolved.name)
            ensure_file_allowed(path.name)
        if not self._under_root(resolved):
            raise OutsideNotesError(f"「{path}」不在筆記根目錄底下，{refused}")
        return resolved

    def _read_file(self, path: Path) -> str:
        with open(self._resolve_inside(path, "未讀取"), "r", encoding="utf-8") as f:
            return f.read()

    def add(
        self,
        repo: str,
        category: str,
        title: str,
        content: str,
        tags: List[str],
        doc_format: str = "doc",
        html: Optional[str] = None,
    ) -> Tuple[str, str]:
        ensure_folder_allowed(repo)
        repo_dir = self.root_dir / sanitize_filename(repo)
        clean_title = note_stem(category, title)
        filename = f"{clean_title}.md"
        target_path = repo_dir / filename
        ensure_file_allowed(filename)
        ensure_file_allowed(title)
        # 建立任何資料夾或檔案之前先確認實際寫入位置
        self._resolve_inside(target_path, "未寫入")
        repo_dir.mkdir(parents=True, exist_ok=True)

        formatted_content = format_note(repo, category, title, content, tags)

        with open(target_path, "w", encoding="utf-8") as f:
            f.write(formatted_content)

        return (
            f"成功寫入本機筆記備份: {filename}",
            str(target_path),
        )

    def list_notes(self, repo: Optional[str] = None) -> List[Dict]:
        notes = []
        if repo:
            ensure_folder_allowed(repo)
            target_dirs = [self.root_dir / sanitize_filename(repo)]
        else:
            target_dirs = [p for p in self.root_dir.iterdir() if not is_no_open(p.name, folder=True) and p.is_dir()]
        # 符號連結或 `..` 指向根目錄以外、或指向 no open 資料夾，也不進入
        target_dirs = [
            p
            for p in target_dirs
            if self._under_root(p.resolve()) and not any(is_no_open(part, folder=True) for part in p.resolve().parts)
        ]

        for r_dir in target_dirs:
            if not r_dir.exists():
                continue
            for file_path in r_dir.glob("*.md"):
                resolved = file_path.resolve()
                # 檔案本身是連結時，依實際位置判斷
                if (
                    not self._under_root(resolved)
                    or any(is_no_open(part, folder=True) for part in resolved.parts[:-1])
                    or is_no_open(file_path.name, folder=False)
                    or is_no_open(resolved.name, folder=False)
                ):
                    continue
                try:
                    stat = file_path.stat()
                    notes.append(
                        {
                            "repo": r_dir.name,
                            "filename": file_path.name,
                            "type": "Markdown 📝",
                            "path": str(file_path),
                            "modified": datetime.datetime.fromtimestamp(
                                stat.st_mtime
                            ).strftime("%Y-%m-%d %H:%M:%S"),
                        }
                    )
                except Exception:
                    pass
        notes.sort(key=lambda x: (x["repo"], x["filename"]))
        return notes

    def search(self, query: str, repo: Optional[str] = None) -> List[Dict]:
        all_notes = self.list_notes(repo)
        query_lower = query.lower()
        results = []

        for note in all_notes:
            file_path = Path(note["path"])
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    content = f.read()

                matched = False
                snippet = ""
                if query_lower in note["filename"].lower():
                    matched = True
                    snippet = "匹配檔名"
                elif query_lower in content.lower():
                    matched = True
                    idx = content.lower().find(query_lower)
                    start = max(0, idx - 40)
                    end = min(len(content), idx + 60)
                    snippet = "..." + content[start:end].replace("\n", " ") + "..."

                if matched:
                    res = dict(note)
                    res["snippet"] = snippet
                    results.append(res)
            except Exception:
                continue

        return results

    def read(self, identifier: str, repo: Optional[str] = None) -> Optional[str]:
        if repo:
            ensure_folder_allowed(repo)
        target = Path(identifier)
        if target.exists() and target.is_file():
            ensure_file_allowed(target.name)
            return self._read_file(target)

        all_notes = self.list_notes(repo)
        for note in all_notes:
            if (
                note["filename"] == identifier
                or note["filename"].lower() == identifier.lower()
                or identifier.lower() in note["filename"].lower()
            ):
                return self._read_file(Path(note["path"]))
        return None
