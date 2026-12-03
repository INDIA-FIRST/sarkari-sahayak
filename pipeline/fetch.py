"""Download official pages and find links that look like notices.

Self-healing built in:
- If a page returns no links or blocks plain requests, it is opened in a headless browser
  (USE_BROWSER=1, Playwright) so pages built with JavaScript still work.
- Scanned PDFs are read with free OCR (Tesseract, English + Hindi).
- discover_replacement() looks for a new notice page on the same site when an old URL keeps failing.

Set FIXTURE_DIR to read pages from local files instead of the internet (tests).
"""
import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
import time
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (compatible; SarkariSahayakBot/1.1; public notice tracker)"
TIMEOUT = 25

KEYWORDS = [
    "recruit", "notification", "advertisement", "advt", "vacanc", "apply", "application",
    "admit", "e-admit", "call letter", "hall ticket", "result", "merit", "selection list",
    "shortlist", "answer key", "exam", "examination", "apprentice", "engagement", "walk-in",
    "interview", "cut-off", "cutoff", "score card", "scorecard",
    "भर्ती", "विज्ञापन", "परिणाम", "प्रवेश पत्र", "परीक्षा", "रिक्ति",
]
SKIP = ["tender", "rti", "annual report", "photo gallery", "contact us", "sitemap", "login",
        "screen reader", "skip to", "feedback", "faq", "archive", "privacy", "disclaimer"]
# Whole-word match, so "rti" doesn't block "advertisement".
SKIP_RE = re.compile(r"\b(" + "|".join(re.escape(s) for s in SKIP) + r")\b")
# Link texts that usually lead to a site's notice page (used for self-repair).
SECTION_RE = re.compile(r"recruit|career|notification|advertis|what'?s new|latest|notice|vacanc|job|result|भर्ती|सूचना", re.I)


def slug(url):
    return hashlib.sha1(url.encode()).hexdigest()[:16]


def _fixture(url):
    fx = os.environ.get("FIXTURE_DIR")
    for ext, ctype in ((".html", "text/html"), (".pdf", "application/pdf"), (".txt", "text/plain")):
        p = os.path.join(fx, slug(url) + ext)
        if os.path.exists(p):
            with open(p, "rb") as f:
                return f.read(), ctype
    raise FileNotFoundError(f"no fixture for {url}")


def get(url):
    """Return (bytes, content_type). Raises on failure."""
    if os.environ.get("FIXTURE_DIR"):
        return _fixture(url)
    r = requests.get(url, headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    time.sleep(1.5)  # be polite to government servers
    return r.content, r.headers.get("content-type", "")


def get_rendered(url):
    """Open the page in a headless browser and return the final HTML (for JavaScript pages)."""
    if os.environ.get("FIXTURE_DIR"):
        raw, _ = _fixture(url + "#rendered")  # tests provide a 'rendered' version
        return raw
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(user_agent=UA)
        pg.goto(url, wait_until="networkidle", timeout=45000)
        pg.wait_for_timeout(1500)
        html = pg.content()
        b.close()
    return html.encode()


def _links(raw, base):
    soup = BeautifulSoup(raw, "html.parser")
    host = urlparse(base).netloc.split(":")[0]
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        text = " ".join(a.get_text(" ").split())
        href = a["href"].strip()
        if not text or href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        url = urljoin(base, href)
        low = text.lower()
        if len(text) < 12 or SKIP_RE.search(low):
            continue
        if not any(k in low for k in KEYWORDS) and not url.lower().endswith(".pdf"):
            continue
        lhost = urlparse(url).netloc.split(":")[0]
        if not (lhost.endswith(host.replace("www.", "")) or lhost.endswith((".gov.in", ".nic.in"))):
            continue
        if url in seen:
            continue
        seen.add(url)
        out.append({"title": text[:300], "url": url})
    return out


def find_notice_links(source):
    """Return (links, how) where how is 'html' or 'browser'."""
    url = source["url"]
    err = None
    try:
        raw, _ = get(url)
        links = _links(raw, url)
        if links:
            return links, "html"
    except Exception as e:  # noqa: BLE001 - try the browser before giving up
        err = e
    if os.environ.get("USE_BROWSER") or os.environ.get("FIXTURE_DIR"):
        try:
            links = _links(get_rendered(url), url)
            if links:
                return links, "browser"
        except Exception as e:  # noqa: BLE001
            err = err or e
    if err:
        raise err
    return [], "html"


def discover_replacement(source):
    """Look on the site's home page for a section page that lists notices. Returns new URL or None."""
    p = urlparse(source["url"])
    home = f"{p.scheme}://{p.netloc}/"
    try:
        raw, _ = get(home)
    except Exception:  # noqa: BLE001
        try:
            raw = get_rendered(home)
        except Exception:  # noqa: BLE001
            return None
    soup = BeautifulSoup(raw, "html.parser")
    cands = []
    for a in soup.find_all("a", href=True):
        text = " ".join(a.get_text(" ").split())
        url = urljoin(home, a["href"].strip())
        if urlparse(url).netloc != p.netloc or url.lower().endswith(".pdf") or url == source["url"]:
            continue
        if text and SECTION_RE.search(text) and url not in cands:
            cands.append(url)
    best, best_n = None, 0
    for u in [home] + cands[:6]:
        try:
            links, _ = find_notice_links({"url": u})
        except Exception:  # noqa: BLE001
            continue
        if len(links) > best_n:
            best, best_n = u, len(links)
    return best if best_n >= 3 else None


def _ocr_pdf(raw, pages=3):
    """Free OCR for scanned PDFs (needs poppler-utils + tesseract-ocr + tesseract-ocr-hin)."""
    if not (shutil.which("pdftoppm") and shutil.which("tesseract")):
        return ""
    with tempfile.TemporaryDirectory() as d:
        pdf = os.path.join(d, "n.pdf")
        with open(pdf, "wb") as f:
            f.write(raw)
        subprocess.run(["pdftoppm", "-r", "200", "-f", "1", "-l", str(pages), "-png", pdf, os.path.join(d, "p")],
                       check=True, capture_output=True, timeout=120)
        texts = []
        for img in sorted(x for x in os.listdir(d) if x.endswith(".png")):
            r = subprocess.run(["tesseract", os.path.join(d, img), "-", "-l", "eng+hin"],
                               capture_output=True, text=True, timeout=120)
            texts.append(r.stdout)
    return "\n".join(texts)


def page_text(url, max_chars=14000):
    """Readable text of a notice. Returns (text, method) with method 'html', 'pdf' or 'ocr'."""
    raw, ctype = get(url)
    method = "html"
    if url.lower().endswith(".pdf") or "pdf" in ctype:
        import pdfplumber
        parts = []
        with pdfplumber.open(io.BytesIO(raw)) as pdf:
            for page in pdf.pages[:5]:
                parts.append(page.extract_text() or "")
        text, method = "\n".join(parts), "pdf"
        if len(text.strip()) < 80:
            text, method = _ocr_pdf(raw), "ocr"
    else:
        soup = BeautifulSoup(raw, "html.parser")
        for t in soup(["script", "style", "nav", "footer", "header"]):
            t.decompose()
        text = soup.get_text("\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return text[:max_chars], method
