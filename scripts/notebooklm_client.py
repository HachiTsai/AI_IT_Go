"""Gemini Notebook MCP 端點的確定性用戶端（不經 AI 代理）。

認證：macOS Keychain 的 `GEMINI_NOTEBOOK_ADC_JSON` 換 access token；
quota project 由環境變數 `GEMINI_NOTEBOOK_PROJECT_ID` 提供，不設預設值。

例外訊息會進公開 Issue，一律只含 HTTP 狀態或錯誤代碼；完整回應只寫到 stderr（本機 log）。
"""

from __future__ import annotations

import getpass
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

import httpx

MCP_URL = "https://notebook.googleapis.com/mcp"
TOKEN_URL = "https://oauth2.googleapis.com/token"
KEYCHAIN_SERVICE = "GEMINI_NOTEBOOK_ADC_JSON"
PROJECT_ENV = "GEMINI_NOTEBOOK_PROJECT_ID"
# MCP 把超過配額包在 isError 文字內，而不是回 HTTP 429
QUOTA_MARKERS = ("RESOURCE_EXHAUSTED", "Resource has been exhausted", "HTTP 429")


class NotebookLMError(RuntimeError):
    """`kind`：`rate_limited` 未寫入可重試；`rejected` 已被拒絕；`ambiguous` 不確定是否已寫入。"""

    def __init__(self, message: str, *, kind: str = "rejected") -> None:
        super().__init__(message)
        self.kind = kind


class KeychainToken:
    """用 Keychain 內的 refresh token 換 access token，到期前重用。"""

    def __init__(self, http: httpx.Client) -> None:
        self._http = http
        self._token = ""
        self._expiry = 0.0

    def __call__(self) -> str:
        if self._token and time.time() < self._expiry - 60:
            return self._token
        try:
            raw = subprocess.check_output(
                ["security", "find-generic-password", "-a", getpass.getuser(), "-s", KEYCHAIN_SERVICE, "-w"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=30,
            ).strip()
            if not raw.startswith("{"):
                raw = bytes.fromhex(raw).decode("utf-8")
            adc = json.loads(raw)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise NotebookLMError(f"無法從 Keychain 讀取 {KEYCHAIN_SERVICE}（{type(exc).__name__}）") from None

        try:
            resp = self._http.post(
                TOKEN_URL,
                data={
                    "client_id": adc["client_id"],
                    "client_secret": adc["client_secret"],
                    "refresh_token": adc["refresh_token"],
                    "grant_type": "refresh_token",
                },
            )
            resp.raise_for_status()
            data = resp.json()
            self._token = data["access_token"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            detail = f"HTTP {status}" if status else type(exc).__name__
            raise NotebookLMError(f"OAuth 換發 token 失敗（{detail}），可能需要重新授權") from None
        self._expiry = time.time() + int(data.get("expires_in", 3600))
        return self._token


class NotebookLMClient:
    def __init__(self, *, project_id: str, token_provider: Callable[[], str], http: httpx.Client) -> None:
        self._project_id = project_id
        self._token_provider = token_provider
        self._http = http

    @classmethod
    def from_environment(cls) -> NotebookLMClient:
        project_id = os.getenv(PROJECT_ENV, "").strip()
        if not project_id:
            raise NotebookLMError(f"未設定環境變數 {PROJECT_ENV}")
        http = httpx.Client(timeout=60.0)
        return cls(project_id=project_id, token_provider=KeychainToken(http), http=http)

    def _call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self._token_provider()}",
            "x-goog-user-project": self._project_id,
            "Accept": "application/json, text/event-stream",
        }
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
        try:
            resp = self._http.post(MCP_URL, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise NotebookLMError(f"{tool}: {type(exc).__name__}", kind="ambiguous") from None

        status = resp.status_code
        if status != 200:
            print(f"[notebooklm] {tool} HTTP {status}: {resp.text[:2000]}", file=sys.stderr)
            kind = "rate_limited" if status == 429 else "ambiguous" if status == 408 or status >= 500 else "rejected"
            raise NotebookLMError(f"{tool}: HTTP {status}", kind=kind)

        try:
            body = resp.json()
            error = body.get("error")
            result = body.get("result") or {}
        except (ValueError, AttributeError):
            print(f"[notebooklm] {tool} 回應無法解析: {resp.text[:2000]}", file=sys.stderr)
            raise NotebookLMError(f"{tool}: 回應無法解析", kind="ambiguous") from None

        if error or result.get("isError"):
            detail = json.dumps(error or result.get("content"), ensure_ascii=False)
            print(f"[notebooklm] {tool} 失敗: {detail[:2000]}", file=sys.stderr)
            code = f"JSON-RPC {error.get('code')}" if error else "isError"
            kind = "rate_limited" if any(m in detail for m in QUOTA_MARKERS) else "rejected"
            raise NotebookLMError(f"{tool}: {code}", kind=kind)

        structured = result.get("structuredContent")
        if not isinstance(structured, dict):
            raise NotebookLMError(f"{tool}: 回應缺少 structuredContent", kind="ambiguous")
        return structured

    def _resource_name(self, tool: str, arguments: dict[str, Any], prefix: str) -> str:
        name = str(self._call(tool, arguments).get("name") or "")
        if not name.startswith(prefix):
            raise NotebookLMError(f"{tool}: 回應的資源名稱格式不符", kind="ambiguous")
        return name

    def _list_all(self, tool: str, key: str, arguments: dict[str, Any]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page_args = dict(arguments)
        while True:
            data = self._call(tool, page_args)
            items.extend(data.get(key) or [])
            token = data.get("nextPageToken")
            if not token:
                return items
            page_args = {**arguments, "pageToken": token}

    def create_notebook(self, title: str) -> str:
        return self._resource_name("create_notebook", {"notebook": {"displayName": title}}, "notebooks/")

    def create_source(self, parent: str, source: dict[str, Any]) -> str:
        return self._resource_name("create_source", {"parent": parent, "source": source}, f"{parent}/sources/")

    def list_sources(self, parent: str) -> list[dict[str, Any]]:
        return self._list_all("list_sources", "sources", {"parent": parent, "pageSize": 100})

    def list_notebooks(self) -> list[dict[str, Any]]:
        return self._list_all("list_notebooks", "notebooks", {"pageSize": 100})
