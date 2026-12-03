# Sarkari Sahayak

Government schemes finder plus live job, result and admit-card updates, in English and Hindi.
Everything runs on free services and maintains itself as far as it safely can.

## What runs by itself

```
Every 6 hours — "Check for new notices" (update.yml)
  1. Visits each official page in data/sources.json and finds new notice links.
     Page built with JavaScript? It retries in a headless browser.
  2. Reads each notice: web page, PDF, or scanned PDF (OCR in English + Hindi).
  3. A free AI (Gemini, Groq as backup) pulls out title, posts, last date, summary in EN + HI.
     If Google/Groq rename or retire a model, it picks the newest working one automatically.
  4. Any date or post count the AI can't quote word-for-word from the notice is dropped.
  5. Clean items      → published straight to the site + Telegram. No action from you.
     Unsure items     → held in data/review.json; one pull request "Notices needing approval".
  6. Expired jobs, results/admit cards older than 30 days, and unapproved items older than
     7 days are removed.
  7. A source that fails 3 runs in a row repairs itself: the bot searches that site's home
     page for its new Recruitment/Notices page and switches to it (old URL kept as orig_url).

Every Monday — "Watch scheme pages" (schemes.yml)
  8. Checks the official page of every scheme in the app. If a page changed, the AI compares
     it with what the app says. If the amount, eligibility, name or end date differs, and the
     AI can quote the official sentence, a GitHub Issue opens telling you exactly what to edit.
```

Every run writes a report to the Actions tab (what was published, held, removed, repaired).

## What still needs you

| When | What | Time |
|---|---|---|
| Once | Setup below | ~30 min |
| When a PR "Notices needing approval" appears | Check the ⚠️ reason, compare with the linked notice, Merge (or close) | 1–2 min |
| When a "Scheme may have changed" issue appears | Edit that scheme in `site/index.html` and its `app_text` in `data/scheme_pages.json`, close the issue | 5 min |
| Rarely | A source the bot couldn't repair stays listed under "Sources that failed" — paste a new URL into `data/sources.json` | 2 min |

Why scheme edits stay manual: eligibility rules are code (age, income, category checks), and a
wrong rule silently tells people they don't qualify. The bot finds the change; a human applies it.

## Setup (about 30 minutes, all free)

1. **GitHub**: create a **public** repository `sarkari-sahayak` (Actions are free on public
   repos). Upload everything here, including the hidden `.github` folder.
2. **Bot permissions**: Settings → Actions → General → Workflow permissions →
   **Read and write permissions** + tick **Allow GitHub Actions to create and approve pull requests**.
3. **Website**: Settings → Pages → Source: **GitHub Actions**.
   Site: `https://<your-username>.github.io/sarkari-sahayak/`.
4. **Free AI key**: aistudio.google.com → API key. In GitHub: Settings → Secrets and variables →
   Actions → secret `GEMINI_API_KEY`. Optional backup: console.groq.com key as `GROQ_API_KEY`.
5. **Telegram (optional)**: @BotFather → /newbot → token. Make a public channel, add the bot as
   admin. Secrets `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` (e.g. `@your_channel`).
   Variable `SITE_URL` = your site link.
6. **First run**: Actions → "Check for new notices" → Run workflow → tick **bootstrap**.
   This marks what's already on the official sites as seen, so you don't get hundreds of old notices.
   Then Actions → "Watch scheme pages" → Run workflow (first run only records the pages).
7. Done. Turn on GitHub notifications in the GitHub app so approval PRs and scheme issues reach your phone.

## Handy edits

- **Add by hand**: edit `data/exams.json`. Each item: `n` name, `d`/`x` English+Hindi text,
  `u` official link, `c` central/state/psu/student, `st` state code or "", `added` YYYY-MM-DD,
  jobs also `deadline`. Pushing to main redeploys the site.
- **Watch more sites**: add `{"name","url","c","st"}` to `data/sources.json`.
- **Pin an AI model**: repository variable `GEMINI_MODEL` (normally not needed).
- **Run now**: Actions → pick the workflow → Run workflow.

## Limits to know

- Free AI tiers have daily limits; each run handles at most 25 new notices, the rest wait.
- OCR on poor scans can misread; a misread date usually fails the quote check and lands in review.
- Self-repair needs the site's home page to link to its notices page. Sites that block bots
  entirely stay in the failed list.
- Nothing here can be tested against the real sites until it runs on GitHub; check the first
  few Actions reports.

## Test locally

```
pip install -r pipeline/requirements.txt reportlab pillow
sudo apt install tesseract-ocr tesseract-ocr-hin poppler-utils
python tests/test_pipeline.py   # fake sites + mock AI; covers every automation above
```

Not a government website. Always confirm details on the official site.
