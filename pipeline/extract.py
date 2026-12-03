"""Turn a notice's text into a structured listing with a free AI model, then check it.

Providers (free tiers): Google Gemini (GEMINI_API_KEY) first, Groq (GROQ_API_KEY) as backup.
Set MOCK_LLM=1 to use a simple offline stand-in (tests only).

Hallucination guard: the model must quote the exact sentence it took the last date and
number of posts from. If the quote is not found in the notice text, that field is dropped
and the item is flagged for review.
"""
import datetime as dt
import hashlib
import json
import os
import re

import requests

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")

PROMPT = """You read an Indian government notice and return ONE JSON object, nothing else.
Use only facts written in the notice. If something is not written, use null. Never guess.

Fields:
- "relevant": true only if this is a recruitment notification, an admit card / call letter release, or a result / merit / selection list. Otherwise false.
- "kind": "job" (applications invited), "admit" (admit card/call letter), or "result".
- "title": short name, e.g. "OSSC CHSL 2026" or "BEL Probationary Engineer".
- "org": the organisation.
- "posts": total number of posts as an integer, or null.
- "last_date": last date to apply as "YYYY-MM-DD", or null.
- "event_date": exam/interview date as "YYYY-MM-DD", or null.
- "qualification": very short, e.g. "10th pass", "B.Tech", or null.
- "summary_en": one plain sentence, under 30 words, for a job seeker.
- "summary_hi": the same sentence in simple Hindi.
- "quote_last_date": the exact words from the notice that state the last date, or null.
- "quote_posts": the exact words from the notice that state the number of posts, or null.

Link title: {title}
Notice text:
\"\"\"
{text}
\"\"\"
"""

HI_MONTHS = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]
EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _json_from(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON in model reply")
    return json.loads(m.group(0))


MODEL_NOTE = []  # filled when a model is swapped automatically, shown in the run summary


def pick_gemini_model(models):
    """Choose the newest stable 'flash' model that supports generateContent."""
    def ver(name):
        m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
        return float(m.group(1)) if m else 0.0
    ok = [m["name"].split("/")[-1] for m in models
          if "generateContent" in m.get("supportedGenerationMethods", [])
          and "flash" in m["name"] and not re.search(r"preview|exp|image|tts|live|thinking|lite", m["name"])]
    ok.sort(key=lambda n: (ver(n), n.endswith("latest")), reverse=True)
    return ok[0] if ok else None


def call_gemini(prompt):
    global GEMINI_MODEL
    key = os.environ["GEMINI_API_KEY"]
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    r = requests.post(url, params={"key": key}, json=body, timeout=60)
    if r.status_code == 404:  # model renamed or retired: find the current one and retry
        lst = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                           params={"key": key, "pageSize": 200}, timeout=30)
        lst.raise_for_status()
        new = pick_gemini_model(lst.json().get("models", []))
        if new and new != GEMINI_MODEL:
            MODEL_NOTE.append(f"Gemini model '{GEMINI_MODEL}' not found; switched to '{new}' automatically.")
            GEMINI_MODEL = new
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
            r = requests.post(url, params={"key": key}, json=body, timeout=60)
    r.raise_for_status()
    return _json_from(r.json()["candidates"][0]["content"]["parts"][0]["text"])


def call_groq(prompt):
    global GROQ_MODEL
    key = os.environ["GROQ_API_KEY"]
    hdr = {"Authorization": f"Bearer {key}"}

    def post():
        return requests.post("https://api.groq.com/openai/v1/chat/completions", headers=hdr,
                             json={"model": GROQ_MODEL, "temperature": 0,
                                   "response_format": {"type": "json_object"},
                                   "messages": [{"role": "user", "content": prompt}]}, timeout=60)
    r = post()
    if r.status_code in (400, 404) and "model" in r.text.lower():  # model retired: pick another
        ids = [m["id"] for m in requests.get("https://api.groq.com/openai/v1/models", headers=hdr, timeout=30).json().get("data", [])]
        pref = [i for i in ids if "gpt-oss-120b" in i] + [i for i in ids if "70b" in i] + [i for i in ids if "whisper" not in i and "guard" not in i]
        if pref and pref[0] != GROQ_MODEL:
            MODEL_NOTE.append(f"Groq model '{GROQ_MODEL}' unavailable; switched to '{pref[0]}' automatically.")
            GROQ_MODEL = pref[0]
            r = post()
    r.raise_for_status()
    return _json_from(r.json()["choices"][0]["message"]["content"])


def mock_llm(title, text):
    """Offline stand-in for tests: simple regex reading, same output shape."""
    low = (title + " " + text).lower()
    kind = "result" if "result" in low or "merit" in low else "admit" if "admit" in low or "call letter" in low else "job"
    m = re.search(r"last date[^\n]*?(\d{2})[./-](\d{2})[./-](\d{4})", text, re.I)
    p = re.search(r"(\d{1,6})\s+(?:posts|vacancies)", text, re.I)
    return {"relevant": True, "kind": kind, "title": title[:80], "org": None,
            "posts": int(p.group(1)) if p else None,
            "last_date": f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None,
            "event_date": None, "qualification": None,
            "summary_en": f"Official notice: {title[:120]}.", "summary_hi": f"आधिकारिक सूचना: {title[:120]}।",
            "quote_last_date": m.group(0) if m else None, "quote_posts": p.group(0) if p else None}


def ask_model(title, text):
    if os.environ.get("MOCK_LLM"):
        return mock_llm(title, text), "mock"
    prompt = PROMPT.replace("{title}", title).replace("{text}", text)
    errors = []
    if os.environ.get("GEMINI_API_KEY"):
        try:
            return call_gemini(prompt), "gemini"
        except Exception as e:  # noqa: BLE001 - fall through to the backup provider
            errors.append(f"gemini: {e}")
    if os.environ.get("GROQ_API_KEY"):
        try:
            return call_groq(prompt), "groq"
        except Exception as e:  # noqa: BLE001
            errors.append(f"groq: {e}")
    raise RuntimeError("; ".join(errors) or "no AI key set (GEMINI_API_KEY or GROQ_API_KEY)")


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _date(s):
    try:
        return dt.date.fromisoformat(s) if s else None
    except ValueError:
        return None


def fmt(d, lang):
    return f"{d.day} {(HI_MONTHS if lang == 'hi' else EN_MONTHS)[d.month - 1]} {d.year}"


def check(data, text, today):
    """Drop fields whose quote is not in the notice. Returns (data, list_of_flags)."""
    flags, ntext = [], _norm(text)
    for field, quote in (("last_date", "quote_last_date"), ("posts", "quote_posts")):
        if data.get(field) in (None, ""):
            continue
        q = data.get(quote)
        if not q or _norm(q) not in ntext or len(_norm(q)) < 4:
            flags.append(f"{field} not found word-for-word in notice; removed")
            data[field] = None
    if data.get("last_date") and not _date(data["last_date"]):
        flags.append("last_date not a valid date; removed")
        data["last_date"] = None
    d = _date(data.get("last_date"))
    if d and data.get("kind") == "job" and d < today:
        flags.append("deadline already passed")
    if data.get("posts") is not None:
        try:
            data["posts"] = int(data["posts"])
            if not 0 < data["posts"] < 200000:
                raise ValueError
        except (TypeError, ValueError):
            flags.append("posts not a sensible number; removed")
            data["posts"] = None
    return data, flags


def to_item(data, link, source, today):
    """Build an entry in the site's format."""
    d = _date(data.get("last_date"))
    ev = _date(data.get("event_date"))
    posts = data.get("posts")
    if data["kind"] == "job":
        en = (f"Apply by {fmt(d, 'en')}" if d else "See notice for last date") + (f" · {posts:,} posts" if posts else "")
        hi = (f"{fmt(d, 'hi')} तक आवेदन" if d else "अंतिम तिथि सूचना में देखें") + (f" · {posts:,} पद" if posts else "")
    elif data["kind"] == "admit":
        en = "Admit card released" + (f"; exam {fmt(ev, 'en')}" if ev else "")
        hi = "एडमिट कार्ड जारी" + (f"; परीक्षा {fmt(ev, 'hi')}" if ev else "")
    else:
        en, hi = f"Released {fmt(today, 'en')}", f"{fmt(today, 'hi')} को जारी"
    item = {
        "id": hashlib.sha1(link.encode()).hexdigest()[:12],
        "c": source.get("c", "central"), "st": source.get("st", ""),
        "n": (data.get("title") or "Notice")[:90],
        "d": [en, hi],
        "x": [(data.get("summary_en") or "")[:220], (data.get("summary_hi") or "")[:220]],
        "u": link,
        "k": " ".join(filter(None, [data.get("org"), data.get("qualification"), source.get("name")])).lower(),
        "added": today.isoformat(),
    }
    if d:
        item["deadline"] = d.isoformat()
    if data["kind"] != "job":
        item["s"] = "out"
    return item
