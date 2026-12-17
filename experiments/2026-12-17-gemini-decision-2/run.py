"""用 gemini-decision-2 判斷新聞是否值得收進財經科技日報，並與標籤比對。

用法（只用標準函式庫，金鑰從 macOS Keychain 服務 GEMINI_API_KEY 讀取）：
    python3 run.py articles.json labels.json [--version v2]

articles.json：[{"id", "title", "source", "excerpt"}]；labels.json：[{"id", "relevant", "borderline"}]
"""

import argparse
import getpass
import json
import subprocess
import time
import urllib.error
import urllib.request

URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
MODEL = "gemini-decision-2"
INSTRUCTIONS = "這則新聞值得收進一份給台股與美股投資人看的「財經科技日報」嗎？"
BASE_TRUE = "內容涉及金融市場、總體經濟、央行與利率、影響企業的政策或法規、產業動態、上市公司或重要科技公司的營運。"
CRITERIA = {
    "v1": {
        "true_description": BASE_TRUE,
        "false_description": "娛樂、體育、社會案件、天氣、健康、純政治攻防、生活消費，或只是字面出現財經詞彙但對投資判斷沒有參考價值。",
    },
    "v2": {
        "true_description": BASE_TRUE + "從民生角度談總體經濟的報導也要收，例如物價與外食通膨、薪資、房貸與購屋負擔、電價與油價。",
        "false_description": "娛樂、體育、社會案件、天氣、健康、純政治攻防、消費優惠與生活小資訊，或只是字面出現財經詞彙但對投資判斷沒有參考價值。"
        "美國個別州或城市的經濟與就業數據、州政府失業救濟系統等地方新聞不收（全美層級的數據要收）。",
    },
}
DROP_BELOW, KEEP_FROM = 0.2, 0.8


def decide(article: dict, criteria: dict, key: str) -> dict:
    body = json.dumps(
        {
            "model": MODEL,
            "input": f"標題：{article['title']}\n來源：{article['source']}\n內文：{article['excerpt'][:1500]}",
            "questions": {"relevant": {"type": "noul", "instructions": INSTRUCTIONS, "criteria": criteria}},
        }
    ).encode()
    for attempt in range(5):
        req = urllib.request.Request(URL, body, {"x-goog-api-key": key, "Content-Type": "application/json"})
        started = time.time()
        try:
            resp = json.load(urllib.request.urlopen(req, timeout=60))
            return {
                "p": resp["answers"]["relevant"]["noul"],
                "tokens": resp["usage"]["total_input_tokens"],
                "sec": time.time() - started,
            }
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 503):
                raise
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(2 ** (attempt + 2))
    raise SystemExit(f"id={article['id']} 重試用盡")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("articles")
    parser.add_argument("labels")
    parser.add_argument("--version", choices=sorted(CRITERIA), default="v2")
    args = parser.parse_args()
    key = subprocess.check_output(
        ["security", "find-generic-password", "-a", getpass.getuser(), "-s", "GEMINI_API_KEY", "-w"], text=True
    ).strip()
    with open(args.articles) as fh:
        articles = json.load(fh)
    with open(args.labels) as fh:
        labels = {row["id"]: row for row in json.load(fh)}

    rows = []
    for article in articles:
        rows.append({"id": article["id"], **decide(article, CRITERIA[args.version], key)})
        time.sleep(0.3)

    keep = [r for r in rows if r["p"] >= KEEP_FROM]
    drop = [r for r in rows if r["p"] < DROP_BELOW]
    print(f"{args.version} n={len(rows)} 自動收 {len(keep)} 自動丟 {len(drop)} 複查 {len(rows) - len(keep) - len(drop)}")
    print(f"自動收但標為不收：{[r['id'] for r in keep if not labels[r['id']]['relevant']]}")
    print(f"自動丟但標為要收：{[r['id'] for r in drop if labels[r['id']]['relevant']]}")
    secs = sorted(r["sec"] for r in rows)
    if secs:
        print(f"input tokens {sum(r['tokens'] for r in rows)}，中位延遲 {secs[len(secs) // 2]:.2f} 秒")


if __name__ == "__main__":
    main()
