"""Gemini 可用模型每月清單（回報在公告欄的長期追蹤子議題，編號見 workflow 的 TRACKING_ISSUE）。

只呼叫 models.list，不呼叫 generateContent（不消耗 token），與子議題本文裡的上次清單比較，
產生新的子議題本文與摘要留言，不寫入 repo。清單只代表金鑰看得到模型，不代表實際呼叫會成功。只用標準函式庫。

環境變數：
- GEMINI_API_KEY（或 Gemini_API）：Gemini 金鑰，必填
- PREVIOUS_BODY_FILE：選填，目前子議題本文（用來比較新增與消失）
- GITHUB_BODY_FILE：選填，新的子議題本文（Markdown）輸出路徑
- GITHUB_COMMENT_FILE：選填，摘要留言（Markdown）輸出路徑

用法：
    python scripts/gemini_model_check.py
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://generativelanguage.googleapis.com/v1beta"
TZ = dt.timezone(dt.timedelta(hours=8))
NOTICE = "本清單只取自 `models.list`，沒有實際呼叫任何模型；列出不代表呼叫一定成功。"


def _request(url: str, *, data: dict | None = None, headers: dict | None = None, timeout: int = 120):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read() or b"{}")
        except json.JSONDecodeError:
            payload = {}
        return e.code, payload


def list_models(key: str) -> tuple[list[str], list[str]]:
    """回傳（所有可見模型, 支援 generateContent 的模型），名稱不含 models/ 前綴。"""
    visible, generate = [], []
    token = ""
    while True:
        url = f"{API}/models?pageSize=1000"
        if token:
            url += f"&pageToken={token}"
        status, payload = _request(url, headers={"x-goog-api-key": key})
        if status != 200:
            raise RuntimeError(f"models.list 失敗：HTTP {status}")
        for m in payload.get("models", []):
            name = m["name"].removeprefix("models/")
            visible.append(name)
            if "generateContent" in m.get("supportedGenerationMethods", []):
                generate.append(name)
        token = payload.get("nextPageToken", "")
        if not token:
            return sorted(visible), sorted(generate)


def compare(previous: dict, visible: list[str], generate: list[str]) -> dict:
    prev_visible = set(previous.get("visible", []))
    return {
        "prev_date": previous.get("date", ""),
        "prev_visible_count": len(prev_visible),
        "prev_generate_count": len(previous.get("generate", [])),
        "added": sorted(set(visible) - prev_visible) if prev_visible else [],
        "removed": sorted(prev_visible - set(visible)) if prev_visible else [],
    }


def parse_previous(body: str) -> dict:
    """從子議題本文讀回上次清單；讀不到表格時回傳空 dict（純函式）。"""
    rows = re.findall(r"^\| `([^`]+)` \| (支援|—) \|", body, flags=re.MULTILINE)
    if not rows:
        return {}
    date = re.search(r"\*\*最後更新：(\d{4}-\d{2}-\d{2})\*\*", body)
    return {
        "date": date.group(1) if date else "",
        "visible": [name for name, _ in rows],
        "generate": [name for name, mark in rows if mark == "支援"],
    }


def list_section(visible: list[str], generate: list[str], diff: dict) -> list[str]:
    """本次變更與完整清單（純函式）。parse_previous 依賴這裡的表格格式。"""
    lines = [f"金鑰可見 {len(visible)} 個模型，其中 {len(generate)} 個支援 `generateContent`。", "", NOTICE, ""]
    lines += [f"## 與 {diff['prev_date'] or '上次'} 紀錄比較", ""]
    if diff["prev_visible_count"]:
        lines.append(f"- 金鑰可見模型由 {diff['prev_visible_count']} 個變為 {len(visible)} 個，"
                     f"支援 `generateContent` 的由 {diff['prev_generate_count']} 個變為 {len(generate)} 個。")
        lines.append("- 新增可見：" + ("、".join(f"`{m}`" for m in diff["added"]) or "無") + "。")
        lines.append("- 不再出現：" + ("、".join(f"`{m}`" for m in diff["removed"]) or "無") + "。")
    else:
        lines.append("- 沒有上次的可見模型清單。")
    supported = set(generate)
    lines += ["", "## 所有可見模型", "", "| 模型 | generateContent |", "| :--- | :--- |"]
    lines += [f"| `{m}` | {'支援' if m in supported else '—'} |" for m in visible]
    return lines


def issue_body(date: str, visible: list[str], generate: list[str], diff: dict) -> str:
    """覆蓋長期追蹤子議題的本文。"""
    lines = [
        "> 本文由 `gemini-model-check.yml` 每月 25 日自動產生，手動修改會被覆蓋。歷次摘要見留言。",
        "",
        f"**最後更新：{date}**",
        "",
    ]
    return "\n".join(lines + list_section(visible, generate, diff)) + "\n"


def issue_comment(date: str, visible: list[str], generate: list[str], diff: dict) -> str:
    """追加到長期追蹤子議題的摘要留言。"""
    rows = [
        f"#### {date} 模型清單（執行者：GitHub Actions）",
        "",
        f"- 金鑰可見 {len(visible)} 個模型，其中 {len(generate)} 個支援 generateContent。",
    ]
    if diff["prev_visible_count"]:
        rows.append("- 新增可見：" + (", ".join(diff["added"]) or "無"))
        rows.append("- 不再出現：" + (", ".join(diff["removed"]) or "無"))
    return "\n".join(rows) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--date", default=dt.datetime.now(TZ).date().isoformat())
    args = parser.parse_args(argv)

    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("Gemini_API")
    if not key:
        print("缺少 GEMINI_API_KEY", file=sys.stderr)
        return 2

    visible, generate = list_models(key)
    if not visible:
        # 空清單多半是 API 異常，中止以免覆蓋既有紀錄
        raise RuntimeError("models.list 回傳空清單")
    previous_file = os.environ.get("PREVIOUS_BODY_FILE")
    previous = parse_previous(Path(previous_file).read_text(encoding="utf-8")) if previous_file else {}
    diff = compare(previous, visible, generate)
    print(f"可見 {len(visible)}，generateContent {len(generate)}；上次可見 {diff['prev_visible_count']}")
    print(f"新增：{diff['added']}；不再出現：{diff['removed']}")

    body = issue_body(args.date, visible, generate, diff)
    outputs = {"GITHUB_BODY_FILE": body, "GITHUB_COMMENT_FILE": issue_comment(args.date, visible, generate, diff)}
    for env, text in outputs.items():
        path = os.environ.get(env)
        if path:
            Path(path).write_text(text, encoding="utf-8")
            print(f"已寫入 {env}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
