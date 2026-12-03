"""Main job: find new notices, read them with AI, publish the verified ones, queue the rest.

  python pipeline/run.py               normal run
  python pipeline/run.py --bootstrap   first run: mark current links as seen (no flood of old notices)
  python pipeline/run.py --today 2026-12-03   pretend it's a given date (tests)

What happens automatically:
- Items that pass every check go straight into data/exams.json (published by the workflow).
- Items with any doubt go into data/review.json and a pull request for you.
- Review items not approved within REVIEW_DAYS, or whose deadline passes, are dropped.
- Expired jobs, old results/admit cards and stale "coming soon" items are removed.
- A source that fails FAIL_LIMIT runs in a row is repaired: the bot looks for a new notice
  page on the same site and updates data/sources.json.
"""
import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from fetch import discover_replacement, find_notice_links, page_text  # noqa: E402
import extract  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("DATA_DIR", os.path.join(ROOT, "data"))
OUT = os.environ.get("OUT_DIR", ROOT)
MAX_NEW_PER_RUN = int(os.environ.get("MAX_NEW_PER_RUN", "25"))  # stays within free AI limits
RESULT_DAYS, SOON_DAYS, REVIEW_DAYS, FAIL_LIMIT = 30, 60, 7, 3
BUCKET = {"job": "open", "admit": "admit", "result": "results"}


def load(name, default):
    p = os.path.join(DATA, name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save(name, obj):
    with open(os.path.join(DATA, name), "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")


def days(a, b):
    return (a - dt.date.fromisoformat(b)).days


def expire(ex, today):
    removed = []
    def keep(it, key):
        if key == "open" and it.get("deadline") and dt.date.fromisoformat(it["deadline"]) < today:
            return False
        if key in ("results", "admit") and it.get("added") and days(today, it["added"]) > RESULT_DAYS:
            return False
        if key == "soon" and it.get("added") and days(today, it["added"]) > SOON_DAYS:
            return False
        return True
    for key in ("open", "soon", "results", "admit"):
        kept = [it for it in ex[key] if keep(it, key)]
        removed += [it["n"] for it in ex[key] if it not in kept]
        ex[key] = kept
    return removed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bootstrap", action="store_true")
    ap.add_argument("--today")
    a = ap.parse_args()
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()

    src_file = load("sources.json", {"sources": []})
    sources = src_file["sources"]
    seen = load("seen.json", {})
    health = load("health.json", {})
    review = load("review.json", {"items": []})
    ex = load("exams.json", {"updated": "", "open": [], "soon": [], "results": [], "admit": []})
    known = {it.get("u") for k in ("open", "soon", "results", "admit") for it in ex[k]} | {r["item"]["u"] for r in review["items"]}

    published, queued, notes, failed, healed, sources_changed = [], [], [], [], [], False
    candidates = []

    # 1. Visit every source; repair the ones that keep failing.
    for src in sources:
        h = health.setdefault(src["url"], {"fails": 0})
        try:
            links, how = find_notice_links(src)
            if not links:
                raise RuntimeError("no notice links found")
            h.update(fails=0, last_ok=today.isoformat(), via=how)
            h.pop("error", None)
        except Exception as e:  # noqa: BLE001 - one bad site must not stop the run
            h["fails"] = h.get("fails", 0) + 1
            h["error"] = f"{e.__class__.__name__}: {str(e)[:100]}"
            failed.append(f"{src['name']} ({h['fails']} in a row): {h['error']}")
            links = []
            if h["fails"] >= FAIL_LIMIT:
                new = discover_replacement(src)
                if new:
                    healed.append(f"{src['name']}: {src['url']} → {new}")
                    src.setdefault("orig_url", src["url"])
                    health.pop(src["url"], None)
                    src["url"] = new
                    health[new] = {"fails": 0, "last_ok": today.isoformat(), "healed_from": src["orig_url"]}
                    sources_changed = True
                    try:
                        links, _ = find_notice_links(src)
                    except Exception:  # noqa: BLE001
                        links = []
        for ln in links:
            if ln["url"] in seen or ln["url"] in known:
                continue
            if a.bootstrap:
                seen[ln["url"]] = today.isoformat()
            else:
                candidates.append((src, ln))

    # 2. Read new notices with AI, verify, publish or queue.
    for src, ln in candidates[:MAX_NEW_PER_RUN]:
        url = ln["url"]
        try:
            text, method = page_text(url)
            if len(text) < 80:
                notes.append(f"- [{ln['title']}]({url}): too little readable text (tried {method}). Skipped.")
                seen[url] = today.isoformat()
                continue
            data, provider = extract.ask_model(ln["title"], text)
            seen[url] = today.isoformat()
            if not data.get("relevant") or data.get("kind") not in BUCKET:
                continue
            data, flags = extract.check(data, text, today)
            if "deadline already passed" in flags:
                continue
            if data["kind"] == "job" and not data.get("last_date"):
                flags.append("no verified last date")
            item = extract.to_item(data, url, src, today)
            bucket = BUCKET[data["kind"]]
            line = f"- **{item['n']}** ({bucket}, {src['name']}): {item['d'][0]} [notice]({url}) _{provider}, {method}_"
            if flags:
                review["items"].append({"bucket": bucket, "item": item, "flags": flags, "added": today.isoformat()})
                queued.append(line + "\n  - ⚠️ " + "; ".join(flags))
            else:
                ex[bucket].insert(0, item)
                published.append(line)
        except Exception as e:  # noqa: BLE001
            notes.append(f"- [{ln['title']}]({url}): could not process ({e.__class__.__name__}). Will retry next run.")

    # 3. Clean-up.
    removed = expire(ex, today)
    before = len(review["items"])
    review["items"] = [r for r in review["items"]
                       if days(today, r["added"]) <= REVIEW_DAYS
                       and not (r["item"].get("deadline") and dt.date.fromisoformat(r["item"]["deadline"]) < today)]
    dropped = before - len(review["items"])

    changed = bool(published or removed)
    if changed:
        ex["updated"] = today.isoformat()
    save("exams.json", ex)
    save("seen.json", seen)
    save("health.json", health)
    save("review.json", review)
    if sources_changed:
        save("sources.json", src_file)

    # 4. Reports.
    left = max(0, len(candidates) - MAX_NEW_PER_RUN)
    summary = [f"## Notice run {today.isoformat()}", "", "### Published automatically"] + (published or ["- none"])
    if queued:
        summary += ["", "### Waiting for your approval"] + queued
    if removed:
        summary += ["", "### Removed (expired)"] + [f"- {n}" for n in removed]
    if healed:
        summary += ["", "### Sources repaired automatically"] + [f"- {h}" for h in healed]
    if extract.MODEL_NOTE:
        summary += ["", "### AI model"] + [f"- {m}" for m in extract.MODEL_NOTE]
    if dropped:
        summary += ["", f"_{dropped} unapproved item(s) older than {REVIEW_DAYS} days or past deadline were dropped._"]
    if left:
        summary += ["", f"_{left} more new links waiting for the next run._"]
    if notes:
        summary += ["", "### Notes"] + notes
    if failed:
        summary += ["", "<details><summary>Sources that failed this run</summary>", ""] + [f"- {f}" for f in failed] + ["", "</details>"]
    if a.bootstrap:
        summary = [f"Bootstrap: marked {len(seen)} existing links as seen."]
    text = "\n".join(summary) + "\n"
    with open(os.path.join(OUT, "run_summary.md"), "w", encoding="utf-8") as f:
        f.write(text)
    pr = ["Items the bot wasn't fully sure about. Check each against its notice.",
          "Edit `data/exams.json` in this PR if needed, then **merge to publish**. Close the PR to skip them;",
          f"unapproved items are dropped after {REVIEW_DAYS} days.", ""]
    pr += [f"- **{r['item']['n']}** ({r['bucket']}): {r['item']['d'][0]} [notice]({r['item']['u']})\n  - ⚠️ {'; '.join(r['flags'])}" for r in review["items"]]
    with open(os.path.join(OUT, "pr_body.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(pr) + "\n")
    gh = os.environ.get("GITHUB_OUTPUT")
    if gh:
        with open(gh, "a") as f:
            f.write(f"published={'true' if changed else 'false'}\nreview={'true' if review['items'] else 'false'}\n")
    print(text)


if __name__ == "__main__":
    main()
