# kb-sync: help-center → Markdown → vector store, daily

Mirrors the OptiSigns help center (399 articles) into a vector store that backs an "OptiBot"
support assistant, and keeps it fresh with a daily delta job. The store is **Gemini File Search**
by default; an **OpenAI vector store** backend sits behind the same interface (`PROVIDER=openai`).

```
Zendesk Help Center API ─► clean Markdown (articles/*.md) ─► diff vs. store ─► upload only new/changed
```

## Setup

```bash
cp .env.sample .env            # add GEMINI_API_KEY (free at aistudio.google.com/apikey; API_KEY also works)
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
```

## Run locally

```bash
python main.py --scrape-only   # just write articles/*.md (no key needed)
python main.py --dry-run       # show added/updated/skipped, change nothing
python main.py                 # full run: scrape → delta → upload
python ask.py "How do I add a YouTube video?"
python web/server.py           # OptiBot chat widget on http://localhost:8000
pytest -q                      # 37 tests, no network or keys needed
docker build -t kb-sync . && docker run --rm -e API_KEY=AIza... kb-sync main.py   # runs once, exits 0
```

The first run creates a store named `optibot-kb` (or uses `VECTOR_STORE_ID`). Exit codes: 0 ok, 1 an upload
or the scrape failed, 2 missing key/config.

## How it works

- **Scrape:** the public Help Center API (`/api/v2/help_center/en-us/articles.json`), paginated with retries.
  The API returns only the article body, so there is no site chrome to fight. The remaining noise is stripped
  in [kbsync/convert.py](kbsync/convert.py): inline styles, the "Related Articles" link list (it matches unrelated
  questions and hurts retrieval), and the marketing sign-off. Headings, code blocks, tables and links are kept;
  in-page anchors are rewritten to Markdown heading slugs, relative URLs made absolute, YouTube/Canva iframes
  turned into links, NOTE/TIP boxes into blockquotes. `scripts/audit_markdown.py` checks the corpus
  (0 raw-HTML leftovers; the 6 dead anchors are already broken in the source articles).
- **File format:** `<article-id>-<slug>.md`, starting with `# Title` and `Article URL: …`. The URL sits in the
  text so the bot can cite it as the system prompt asks.
- **Chunking:** fixed window, **500 tokens, 100 overlap**, same on both backends (Gemini caps chunks at 512).
  Articles are step-by-step guides (median ~1.1k tokens, max 7.5k); 500 tokens keeps one heading plus its steps
  together, and the overlap keeps a step attached to the sentence that introduces it. Neither API reports chunk
  counts, so the logs show an estimate made with `tiktoken` using the same window (~1,560 for the full corpus).
- **Delta:** each uploaded file carries `article_id` + `content_hash` (SHA-256 of the Markdown) as store metadata
  (Gemini `custom_metadata` / OpenAI `attributes`), so **the store is the state** and the container needs no disk or DB. Each run: new → *added*,
  hash changed → *updated* (new file first, then the old one is deleted), same → *skipped*, gone → *removed*
  (only after a complete, plausible scrape, so an API hiccup can't wipe the knowledge base).

## Daily job & logs

- **DigitalOcean App Platform** scheduled job, `0 2 * * *` UTC, built from this Dockerfile: _logs link TBD_
- **Public mirror:** [GitHub Actions `daily-sync`](https://github.com/KaTran-68/katran-kb-sync/actions/workflows/daily-sync.yml) runs the same image at
  14:00 UTC; open any run for the logs and the `last-run` artefact (`last_run.json`).

Each run ends with one summary line plus JSON, e.g.
`SUMMARY scraped=399 added=0 updated=1 skipped=398 removed=0 failed=0 files_uploaded=1 est_chunks_uploaded=4`

## Assistant

OptiBot is the verbatim system prompt plus the File Search tool over this store ([ask.py](ask.py): Gemini
`generate_content`, or the OpenAI Responses API since the Assistants API was shut down on 2026-08-26).
AI Studio's playground can't attach a File Search store, so the sanity check runs in a small chat widget
([web/](web/), standard library only) modelled on OptiBot. The free Gemini tier often returns 503 "high demand",
so `ask.py` falls back across models and the widget shows "busy" instead of hanging.

![OptiBot answering "How do I add a YouTube video?" with the article it came from](docs/chat-youtube.png)

## What I cut

Non-English locales; image contents (images are linked, not described); auth and rate limiting on the demo
widget (it binds to localhost only).
