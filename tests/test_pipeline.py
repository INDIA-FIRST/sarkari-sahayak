"""Offline test: fake official sites + mock AI. Run: python tests/test_pipeline.py
Covers: auto-publish, review queue, OCR of scanned PDFs, JavaScript pages, source self-repair,
AI model auto-switch, apply_review, expiry and the scheme-page watcher."""
import datetime as dt, hashlib, json, os, shutil, subprocess, sys, tempfile
from PIL import Image, ImageDraw, ImageFont
from reportlab.pdfgen import canvas

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); PIPE = os.path.join(ROOT, "pipeline")
sys.path.insert(0, PIPE)
slug = lambda u: hashlib.sha1(u.encode()).hexdigest()[:16]
tmp = tempfile.mkdtemp(); fx = os.path.join(tmp, "fx"); data = os.path.join(tmp, "data"); out = os.path.join(tmp, "out")
for d in (fx, data, out): os.makedirs(d)
BASE = "https://www.example-psc.gov.in/"; BROKEN = "https://www.example-ssb.gov.in/old-notices.php"; HOME2 = "https://www.example-ssb.gov.in/"

def pdf(url, lines):
    c = canvas.Canvas(os.path.join(fx, slug(url) + ".pdf"))
    for i, l in enumerate(lines): c.drawString(50, 800 - 20 * i, l)
    c.save()
def html(url, body): open(os.path.join(fx, slug(url) + ".html"), "w").write(f"<html><body>{body}</body></html>")
def scanned_pdf(url, lines):  # text drawn into a picture, no text layer - like a phone scan
    img = Image.new("RGB", (1700, 1000), "white"); dr = ImageDraw.Draw(img)
    try: font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 44)
    except OSError: font = ImageFont.load_default()
    for i, l in enumerate(lines): dr.text((80, 80 + 90 * i), l, fill="black", font=font)
    img.save(os.path.join(fx, slug(url) + ".pdf"), "PDF", resolution=200)
def run(*args, **extra):
    env = dict(os.environ, FIXTURE_DIR=fx, DATA_DIR=data, OUT_DIR=out, MOCK_LLM="1", **extra)
    r = subprocess.run([sys.executable, *args], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-3000:]
    return r.stdout
J = lambda name: json.load(open(os.path.join(data, name), encoding="utf-8"))

# ---- Site 1: normal PSC site ----
job, res, old, scan, nodate = (BASE + p for p in ("notice/advt-12-2026.pdf", "results/je-result.html", "notice/advt-old.pdf", "notice/scan.pdf", "notice/peon.html"))
html(BASE, '''<a href="/notice/advt-12-2026.pdf">Advertisement No. 12/2026 Recruitment of Junior Engineer</a>
<a href="/results/je-result.html">Result of Junior Assistant Exam 2026</a>
<a href="/notice/advt-old.pdf">Recruitment notification for Clerk posts 2025</a>
<a href="/tender/t1.pdf">Tender for printing of exam papers</a>
<a href="/notice/scan.pdf">Notification for Driver recruitment (scanned)</a>
<a href="/notice/peon.html">Recruitment of Peon posts</a>
<a href="/about">About us</a><a href="https://randomsite.com/x">Recruitment news elsewhere</a>''')
pdf(job, ["Example Public Service Commission", "Recruitment of Junior Engineer", "Total 143 posts", "Last date for online application: 20.12.2026", "Qualification: B.Tech"])
html(res, "<p>The result of Junior Assistant Exam 2026 has been declared. Selected candidates list attached.</p>")
pdf(old, ["Recruitment of Clerk", "Total 40 posts", "Last date for online application: 10.01.2026"])
scanned_pdf(scan, ["Recruitment of Driver", "Total 25 posts", "Last date for online application: 24.12.2026", "Qualification: Class 10 pass"])
html(nodate, "<p>Applications are invited for Peon posts. Total 12 posts. Dates will be announced later.</p>")

# ---- Site 2: notice page moved (old URL dead), home page links to new section ----
html(HOME2, '<a href="/about">About</a><a href="/recruitment-2026.php">Recruitment</a><a href="/gallery">Gallery</a>')
html(HOME2 + "recruitment-2026.php", "".join(f'<a href="/n/{i}.html">Recruitment of Constable batch {i}</a>' for i in range(4)))
for i in range(4): html(f"{HOME2}n/{i}.html", f"<p>Applications are invited for Constable batch {i} in the State Police. Total 50 posts. Last date for online application: 2{i}.12.2026</p>")

# ---- Site 3: page built by JavaScript (plain HTML has no links, browser version does) ----
JS = "https://www.example-rrb.gov.in/notices"
html(JS, "<div id=app></div><script>load()</script>")
html(JS + "#rendered", '<a href="/cen-05.html">Recruitment of Technician CEN 05/2026</a>')
html("https://www.example-rrb.gov.in/cen-05.html", "<p>Technician recruitment. Total 300 posts. Last date for online application: 30.12.2026</p>")

json.dump({"sources": [{"name": "Example PSC", "url": BASE, "c": "state", "st": "AS"},
                       {"name": "Example SSB", "url": BROKEN, "c": "central"},
                       {"name": "Example RRB", "url": JS, "c": "central"}]}, open(os.path.join(data, "sources.json"), "w"))
shutil.copy(os.path.join(ROOT, "data", "exams.json"), data)
for n, v in (("seen.json", {}), ("health.json", {}), ("review.json", {"items": []})): json.dump(v, open(os.path.join(data, n), "w"))

# ---- Run 1 ----
print(run(os.path.join(PIPE, "run.py"), "--today", "2026-12-10")[-1500:])
ex, rv, seen, health = J("exams.json"), J("review.json"), J("seen.json"), J("health.json")
names = [i["n"] for i in ex["open"]]
je = next(i for i in ex["open"] if "Junior Engineer" in i["n"])
assert je["deadline"] == "2026-12-20" and "143 posts" in je["d"][0] and je["c"] == "state" and je["st"] == "AS", je
print("ok  clean job published straight to the site")
assert any("Result of Junior Assistant" in i["n"] for i in ex["results"]); print("ok  result published")
drv = next((i for i in ex["open"] if "Driver" in i["n"]), None)
assert drv and drv.get("deadline") == "2026-12-24", (drv, rv)
print("ok  scanned PDF read by OCR and published")
assert any("Technician" in n for n in names); print("ok  JavaScript page read with headless browser")
assert any("Peon" in r["item"]["n"] and "no verified last date" in r["flags"] for r in rv["items"]), rv
assert not any("Peon" in n for n in names); print("ok  unsure item held in review queue, not published")
assert not any("Clerk" in n for n in names) and not any("Clerk" in r["item"]["n"] for r in rv["items"]); print("ok  expired notice skipped")
assert BASE + "tender/t1.pdf" not in seen and "randomsite" not in json.dumps(seen); print("ok  tenders and off-site links ignored")
assert not any("DVC" in n for n in names); print("ok  snapshot item past deadline auto-removed")
assert health[BROKEN]["fails"] == 1, health
assert os.path.exists(os.path.join(out, "run_summary.md")) and "Peon" in open(os.path.join(out, "pr_body.md")).read()

# ---- Runs 2 and 3: broken source fails again, then repairs itself ----
run(os.path.join(PIPE, "run.py"), "--today", "2026-12-11")
assert J("health.json")[BROKEN]["fails"] == 2
run(os.path.join(PIPE, "run.py"), "--today", "2026-12-12")
src = next(s for s in J("sources.json")["sources"] if s["name"] == "Example SSB")
assert src["url"] == HOME2 + "recruitment-2026.php" and src["orig_url"] == BROKEN, src
assert sum("Constable batch" in i["n"] for i in J("exams.json")["open"]) == 4
print("ok  dead source found its new page after 3 failures, and its notices were published")
before = json.dumps(J("exams.json"))
run(os.path.join(PIPE, "run.py"), "--today", "2026-12-12")
assert json.dumps(J("exams.json")) == before; print("ok  re-run adds no duplicates")

# ---- Approve review (PR branch) ----
run(os.path.join(PIPE, "apply_review.py"))
assert J("review.json")["items"] == [] and any("Peon" in i["n"] for i in J("exams.json")["open"]); print("ok  apply_review moves queued items to the site")

# ---- Expiry of review queue after 7 days ----
json.dump({"items": [{"bucket": "open", "item": {"n": "Stale", "u": "x", "d": ["", ""]}, "flags": ["f"], "added": "2026-12-01"}]}, open(os.path.join(data, "review.json"), "w"))
run(os.path.join(PIPE, "run.py"), "--today", "2026-12-12")
assert J("review.json")["items"] == []; print("ok  old review items expire")

# ---- Hallucination guard + model auto-switch ----
from extract import check, pick_gemini_model
d, flags = check({"kind": "job", "last_date": "2026-12-31", "quote_last_date": "Last date 31.12.2026", "posts": 999, "quote_posts": "999 posts"}, "Total 143 posts. Last date 20.12.2026", dt.date(2026, 12, 10))
assert d["last_date"] is None and d["posts"] is None and len(flags) == 2, (d, flags); print("ok  AI numbers not found in the notice are dropped")
G = lambda n: {"name": "models/" + n, "supportedGenerationMethods": ["generateContent"]}
assert pick_gemini_model([G("gemini-2.5-flash"), G("gemini-3.0-flash"), G("gemini-3.1-flash-preview"), G("gemini-3.0-flash-lite"), G("gemini-3.0-pro")]) == "gemini-3.0-flash"
print("ok  renamed/retired Gemini model replaced with newest stable flash")

# ---- Scheme watcher ----
P1 = "https://example-scheme.gov.in/pmkisan"
html(P1, "<p>" + "PM-KISAN gives income support to all landholding farmer families across the country. " * 2 + "</p><p>Farmers receive ₹6,000 per year in three equal instalments paid directly to bank accounts.</p>")
json.dump({"schemes": [{"id": "pmkisan", "scope": "central", "name": "PM-KISAN", "url": P1, "app_text": "₹6,000 a year in three instalments for farmer families"}]}, open(os.path.join(data, "scheme_pages.json"), "w"))
json.dump({}, open(os.path.join(data, "scheme_hashes.json"), "w"))
o = run(os.path.join(PIPE, "watch_schemes.py"), DRY_RUN="1")
assert P1 in J("scheme_hashes.json") and "[issue]" not in o; print("ok  first watch just records the page")
o = run(os.path.join(PIPE, "watch_schemes.py"), DRY_RUN="1"); assert "[issue]" not in o
html(P1, "<p>" + "PM-KISAN gives income support to all landholding farmer families across the country. " * 2 + "</p><p>Farmers receive ₹9,000 per year in three equal instalments paid directly to bank accounts.</p>")
o = run(os.path.join(PIPE, "watch_schemes.py"), DRY_RUN="1")
assert "[issue] Scheme may have changed: PM-KISAN" in o and "₹9,000" in o, o; print("ok  changed amount opens an issue with the official quote")

shutil.rmtree(tmp)
print("\nALL TESTS PASSED")
