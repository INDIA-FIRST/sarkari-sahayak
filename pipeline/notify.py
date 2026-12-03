"""Send new listings to a Telegram channel (free). Runs after you merge an update.

Needs secrets TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (e.g. @your_channel).
Compares data/exams.json with the previous commit and posts only new items.
Set DRY_RUN=1 to print instead of sending.
"""
import json
import os
import subprocess

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LABEL = {"open": "New job", "admit": "Admit card", "results": "Result", "soon": "Coming soon"}


def ids(ex):
    return {it.get("id") or it.get("u") for k in LABEL for it in ex.get(k, [])}


def main():
    with open(os.path.join(ROOT, "data", "exams.json"), encoding="utf-8") as f:
        now = json.load(f)
    try:
        old_raw = subprocess.run(["git", "show", "HEAD~1:data/exams.json"], cwd=ROOT,
                                 capture_output=True, text=True, check=True).stdout
        before = ids(json.loads(old_raw))
    except Exception:  # noqa: BLE001 - first commit: nothing to compare
        before = ids(now)
    site = os.environ.get("SITE_URL", "")
    msgs = []
    for key, label in LABEL.items():
        for it in now.get(key, []):
            if (it.get("id") or it.get("u")) not in before:
                msgs.append(f"{label}: {it['n']}\n{it['d'][0]}\n{it['x'][0]}\nOfficial: {it['u']}" + (f"\nAll updates: {site}" if site else ""))
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    for m in msgs[:20]:
        if os.environ.get("DRY_RUN") or not (token and chat):
            print("---\n" + m)
            continue
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat, "text": m, "disable_web_page_preview": True}, timeout=30).raise_for_status()
    print(f"{len(msgs)} new item(s)")


if __name__ == "__main__":
    main()
