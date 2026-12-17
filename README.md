# kb-sync: help-center → Markdown → vector store, daily

Mirrors the OptiSigns help center (399 articles) into a vector store behind an "OptiBot" assistant and keeps
it fresh with a daily delta job. **Gemini File Search** by default; an **OpenAI vector store** backend sits behind
the same interface (`PROVIDER=openai`). Requirements, interfaces and limits: [SPEC.md](SPEC.md).

```
Zendesk Help Center API ─► clean Markdown (articles/*.md) ─► diff vs. store ─► upload only new/changed
```

## Setup & run locally

```bash
cp .env.sample .env            # add GEMINI_API_KEY (free at aistudio.google.com/apikey; API_KEY also works)
python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt

python main.py --scrape-only   # write articles/*.md only (no key needed)
python main.py --dry-run       # show added/updated/skipped, change nothing
python main.py                 # full run: scrape → delta → upload
python web/server.py           # chat widget on http://localhost:8000 (or: python ask.py "question")
python -m playwright install chromium   # once, for the widget's browser tests
pytest -q                      # 66 tests: units, the whole job offline, the widget in Chromium; no keys
docker build -t kb-sync . && docker run --rm -e API_KEY=<key> kb-sync main.py   # runs once, exits 0
```

The first run creates a store named `optibot-kb` (or uses `VECTOR_STORE_ID`). Exit codes: 0 ok, 1 scrape or
upload failed, 2 missing key/config.

## How it works

- **Scrape:** the public Help Center API, paginated with retries. It returns only the article body, so there is no
  site nav; [convert.py](kbsync/convert.py) strips inline styles, "Related Articles" lists (they confuse retrieval)
  and the marketing sign-off. Headings, code blocks, tables and links are kept. The 1,383 relative in-page links (`#section`)
  stay relative and point at the Markdown heading slugs (6 were already dead in the source). Links between
  articles are already full URLs in the source and are kept as-is. Iframes become links, NOTE/TIP boxes become blockquotes;
  [audit_markdown.py](scripts/audit_markdown.py) confirms 0 raw-HTML leftovers.
- **Files:** `<article-id>-<slug>.md`, starting with `# Title` and `Article URL: …`, so the bot can cite the URL.
- **Chunking:** fixed window, **500 tokens, 100 overlap** (Gemini caps chunks at 512). Articles are step-by-step
  guides (median ~1.1k tokens), so a window holds a heading plus its steps, and the overlap keeps a step attached to
  the sentence that introduces it. Neither API reports chunk counts, so the logs estimate them with `tiktoken`
  (~1,560 total) and check the file count against what the store reports (`store_files_indexed/failed`).
- **Delta:** each file carries `article_id` + `content_hash` (SHA-256 of the Markdown) as store metadata, so **the
  store is the state** and the container needs no disk. The hash decides: new → *added*, changed → *updated*
  (upload the new file, then delete the old one), same → *skipped*. Articles gone from the help center → *removed*,
  but only after a complete scrape, so an API hiccup can't wipe the store.

## Daily job & logs

- **Railway (host):** a cron service built from this Dockerfile, `0 2 * * *` UTC, restart policy *Never*, one
  variable `API_KEY`, so it is the `docker run -e API_KEY=... main.py` from the brief. First run:
  [screenshot of its logs](docs/railway-run.jpg) (`skipped=399 … store_files_indexed=399`, `exit_code: 0`, 14 s).
- **GitHub Actions (public log mirror):** [`daily-sync`](.github/workflows/daily-sync.yml) at `0 14 * * *` UTC runs the
  tests, then the same image. **Logs:** [all runs](https://github.com/KaTran-68/katran-kb-sync/actions/workflows/daily-sync.yml) ·
  [a verified run](https://github.com/KaTran-68/katran-kb-sync/actions/runs/49856973898), each with a `last-run` artefact (`last_run.json`).

Each run ends with a summary line plus JSON:
`SUMMARY scraped=399 added=0 updated=0 skipped=399 removed=0 failed=0 files_uploaded=0 est_chunks_total=1560 store_files_indexed=399 …`
Also verified on Gemini: first run `added=399`, a deleted file `added=1`, an outdated file `updated=1 skipped=398`.
[.do/app.yaml](.do/app.yaml) is the same job as a DigitalOcean spec. It isn't deployed because DigitalOcean needs a card.

## Assistant

The verbatim system prompt plus the File Search tool over this store ([ask.py](ask.py); OpenAI uses the Responses
API, since the Assistants API shut down on 2026-08-26). AI Studio's playground can't attach a File Search store, so
the sanity check runs in a small chat widget modelled on OptiBot ([web/](web/), standard library only). It falls
back to another model when the free tier returns 503s, and it sends the last 6 turns along so follow-ups like
"can I trim it?" keep their context.

![OptiBot answering "How do I add a YouTube video?" with cited Article URLs](docs/chat-youtube.png)

**Cut:** non-English locales, image contents (images are linked, not described), auth on the localhost-only widget.
