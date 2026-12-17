# kb-sync: specification

## Goal

Keep an AI support assistant ("OptiBot") answering from the current OptiSigns help center. A daily job copies
the help center into a vector store, re-uploading only what changed. The assistant answers only from that store
and cites the articles it used.

## Scope

| In | Out |
|---|---|
| All published `en-us` articles at support.optisigns.com | Other locales |
| Article text, headings, code blocks, tables, links | What images show (they stay as links) |
| Gemini File Search (default) or an OpenAI vector store | Self-hosted vector DB |
| A CLI and a local chat widget for checking answers | A public, authenticated chat service |

## Components

| Part | File | Role |
|---|---|---|
| Scraper | [kbsync/zendesk.py](kbsync/zendesk.py) | Reads the Help Center API page by page, with retries |
| Converter | [kbsync/convert.py](kbsync/convert.py) | Turns article HTML into clean Markdown |
| Delta planner | [kbsync/delta.py](kbsync/delta.py) | Compares local hashes with store metadata |
| Stores | [kbsync/stores/](kbsync/stores/) | Gemini / OpenAI: list, upload, delete, stats |
| Job | [main.py](main.py) | scrape → convert → plan → upload → delete → summary |
| Assistant | [ask.py](ask.py) | System prompt + File Search, model fallback, history |
| Widget | [web/](web/) | Chat UI and a small HTTP API (standard library only) |

## Requirements

**R1. Scrape and convert**
- R1.1 Fetch every article from `/api/v2/help_center/en-us/articles.json` (399 today).
- R1.2 Write one file per article, `articles/<id>-<slug>.md`, starting with `# Title` and `Article URL: <url>`.
- R1.3 Keep headings (ATX), fenced code blocks, tables and links. In-page `#anchor` links stay relative and point
  at the Markdown heading slugs.
- R1.4 Remove inline styling, "Related articles" lists, marketing sign-offs and empty markup. The output contains
  no raw HTML (checked by [scripts/audit_markdown.py](scripts/audit_markdown.py)).
- R1.5 The same input always gives the same Markdown, so the content hash only changes when the article changes.

**R2. Chunk and embed**
- R2.1 Fixed window of 500 tokens with 100 tokens of overlap, set on upload (Gemini's maximum is 512).
- R2.2 Each file carries `article_id`, `content_hash` (SHA-256 of the Markdown), `url`, `title` and `updated_at`
  as store metadata.
- R2.3 The logs give the files uploaded and an estimate of the chunks (tiktoken; neither API reports chunk
  counts), plus the file counts the store reports.

**R3. Delta sync**
- R3.1 The store's metadata is the only state. The container needs no disk or database between runs.
- R3.2 For each article: not in the store → *added*; hash differs → *updated*; hash equal → *skipped*.
  In the store but not in the help center → *removed*.
- R3.3 An update uploads the new file first, and deletes the old one only after the upload succeeds.
- R3.4 Removals happen only after a complete scrape (no `--limit`) that returned at least half as many articles as
  the store holds. An empty scrape stops the run before the store is touched.
- R3.5 Duplicate, failed and stuck files of ours are cleaned up on the next run.

**R4. Job interface**

| | |
|---|---|
| Run | `docker run --rm -e API_KEY=<key> kb-sync main.py`, which runs once and exits |
| Flags | `--scrape-only` (no key needed), `--dry-run`, `--limit N`, `--out DIR`, `--log-level` |
| Env | `API_KEY` or `GEMINI_API_KEY` / `OPENAI_API_KEY`, `PROVIDER`, `VECTOR_STORE_ID`, `VECTOR_STORE_NAME`, `ARTICLE_LIMIT`, `LOG_LEVEL` |
| Exit | `0` success · `1` scrape or upload failed · `2` missing key or bad config |
| Output | A `SUMMARY scraped= added= updated= skipped= removed= failed= …` log line, the same data as JSON on stdout, and `articles/last_run.json` |

**R5. Schedule**
- R5.1 Railway cron runs the Docker image daily at 02:00 UTC with only `API_KEY` set, and never restarts it.
- R5.2 GitHub Actions `daily-sync` runs the tests and then the same image daily at 14:00 UTC. Its logs are public
  and each run keeps `last_run.json` as an artefact. Pushes run only the tests.

**R6. Assistant**
- R6.1 It uses the system prompt verbatim, with File Search over the store.
- R6.2 Gemini model chain: `gemini-3.1-flash-lite` → `3.5-flash-lite` → `3.6-flash` → `3.8-flash`. It moves to the
  next model on 404/408/429/5xx or a 30 s timeout, and makes 2 passes before reporting "busy".
- R6.3 Each answer cites up to 3 articles by URL, taken from the `Article URL:` line of the file it retrieved.
- R6.4 The last 6 turns go along with each question (4,000 characters per turn at most), so follow-ups keep
  their context.

**R7. Chat API** (`web/server.py`, bound to 127.0.0.1)

| Request | Response |
|---|---|
| `GET /` | The widget |
| `GET /healthz` | `{"ok": true}` |
| `POST /api/chat {"question", "history": [{"role": "user"\|"assistant", "text"}]}` | `200 {"answer", "sources": [{"title", "url"}], "model"}` |
| Empty or >1,000-character question, bad history, body >64 KB | `400` / `413 {"error"}` |
| Every model busy | `503 {"error": "OptiBot is busy right now…"}` |

The widget escapes the model's output before rendering a small Markdown subset (lists, bold, code, links).

## Security

- No keys in the repo. `.env` is git-ignored, `.env.sample` has empty values, and the logs show only the key's
  length and a short hash.
- The container runs as a non-root user. The chat server listens on localhost only.

## Verification

- 71 `pytest` tests, run on every push, none of which need a key:
  - unit tests for conversion, delta and stores;
  - HTTP tests against the real server;
  - the whole job run offline against a fake help center and store;
  - the widget in Chromium with Playwright, including a check that the page never moves when the chat opens or
    closes.
- Verified against live Gemini:
  - first run `added=399`;
  - a deleted file → `added=1`;
  - an outdated file → `updated=1 skipped=398`;
  - an unchanged run → `skipped=399`, exit 0.
