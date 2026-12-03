"""Weekly: check each scheme's official page and open a GitHub issue if the facts changed.

For every page in data/scheme_pages.json:
  1. Download the text and compare a fingerprint with last week (data/scheme_hashes.json).
  2. If the page changed, ask the AI whether it now states a different amount, eligibility,
     name or end date than the text our app shows.
  3. The AI must quote the official sentence. If the quote is real and something changed,
     an issue is opened (one per scheme, no duplicates) telling you exactly what to edit.

Scheme rules live in site/index.html as code, so the edit itself stays with you;
everything up to that point is automatic.
"""
import hashlib
import json
import os
import re
import sys

import requests

sys.path.insert(0, os.path.dirname(__file__))
from fetch import page_text  # noqa: E402
import extract  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("DATA_DIR", os.path.join(ROOT, "data"))
LABEL = "scheme-watch"

PROMPT = """You compare what an app says about an Indian government scheme with the scheme's official web page.
Return ONE JSON object: {"changed": true/false, "what": "...", "quote": "..."}.
"changed" is true ONLY if the official page clearly states a different benefit amount, a different
eligibility rule (age, income, who qualifies), a new name, or that the scheme has ended or been replaced.
News tickers, other schemes, menus and dates of unrelated events do not count. If unsure, false.
"what": one sentence saying what is different, e.g. "Monthly amount is now ₹2,000, app says ₹1,500".
"quote": the exact sentence from the official page that shows it, or "" if changed is false.

Scheme: {name}
App says: {app}
Official page text:
\"\"\"
{page}
\"\"\"
"""


def load(name, default):
    p = os.path.join(DATA, name)
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else default


def fingerprint(text):
    # Ignore numbers like visitor counters and dates in headers by keeping only longer lines.
    lines = [l.strip() for l in text.splitlines() if len(l.strip()) > 40]
    return hashlib.sha1("\n".join(lines).encode()).hexdigest()


def ask(name, app, page):
    if os.environ.get("MOCK_LLM"):
        m = re.search(r"₹\s?[\d,]+", page)
        app_amounts = set(re.findall(r"₹\s?[\d,]+", app))
        if m and m.group(0) not in app_amounts:
            line = next(l for l in page.splitlines() if m.group(0) in l)
            return {"changed": True, "what": f"Page mentions {m.group(0)}, not in app text", "quote": line.strip()}
        return {"changed": False, "what": "", "quote": ""}
    prompt = PROMPT.replace("{name}", name).replace("{app}", app).replace("{page}", page[:12000])
    if os.environ.get("GEMINI_API_KEY"):
        try:
            return extract.call_gemini(prompt)
        except Exception:  # noqa: BLE001
            pass
    return extract.call_groq(prompt)


def open_issue(title, body):
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not (repo and token) or os.environ.get("DRY_RUN"):
        print(f"[issue] {title}\n{body}\n")
        return
    api, hdr = f"https://api.github.com/repos/{repo}", {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    existing = requests.get(f"{api}/issues", headers=hdr, params={"state": "open", "labels": LABEL, "per_page": 100}, timeout=30).json()
    if any(i.get("title") == title for i in existing if isinstance(i, dict)):
        return
    requests.post(f"{api}/issues", headers=hdr, json={"title": title, "body": body, "labels": [LABEL]}, timeout=30).raise_for_status()


def main():
    schemes = load("scheme_pages.json", {"schemes": []})["schemes"]
    hashes = load("scheme_hashes.json", {})
    by_url = {}
    for s in schemes:
        by_url.setdefault(s["url"], []).append(s)
    flagged, unreachable = 0, []
    for url, group in by_url.items():
        try:
            text, _ = page_text(url, max_chars=20000)
        except Exception as e:  # noqa: BLE001
            unreachable.append(f"{url} ({e.__class__.__name__})")
            continue
        fp = fingerprint(text)
        first_time = url not in hashes
        old = hashes.get(url)
        hashes[url] = fp
        if first_time or fp == old:
            continue  # first visit just records the page; unchanged pages need no AI
        norm = re.sub(r"\s+", " ", text)
        for s in group:
            try:
                r = ask(s["name"], s["app_text"], text)
            except Exception as e:  # noqa: BLE001
                print(f"AI failed for {s['name']}: {e}")
                continue
            quote = (r.get("quote") or "").strip()
            if r.get("changed") and quote and re.sub(r"\s+", " ", quote) in norm:
                flagged += 1
                open_issue(f"Scheme may have changed: {s['name']} ({s['scope']})",
                           f"**What changed:** {r.get('what')}\n\n**Official page says:** \"{quote}\"\n\n"
                           f"**Source:** {url}\n\n**App currently says:** {s['app_text']}\n\n"
                           f"To fix: edit this scheme in `site/index.html` (search for \"{s['name']}\"), "
                           f"update `app_text` for id `{s['id']}` in `data/scheme_pages.json`, then close this issue.")
    with open(os.path.join(DATA, "scheme_hashes.json"), "w", encoding="utf-8") as f:
        json.dump(hashes, f, indent=1)
        f.write("\n")
    print(f"Checked {len(by_url)} pages; {flagged} possible change(s); {len(unreachable)} unreachable.")
    for u in unreachable:
        print(" - unreachable:", u)


if __name__ == "__main__":
    main()
