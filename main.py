"""Daily job: scrape the help center, convert to Markdown, push only the delta to the OpenAI vector store.

    python main.py                 # full run (what the scheduled job executes)
    python main.py --scrape-only   # just write ./articles/*.md, no API key needed
    python main.py --dry-run       # show what would be uploaded/deleted, change nothing

Exit code 0 on success, 1 if any upload failed, 2 on configuration errors.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from kbsync.chunking import count_tokens, estimate_chunks
from kbsync.delta import plan_sync
from kbsync.zendesk import Document, build_documents, fetch_articles

log = logging.getLogger("kbsync")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--limit", type=int, default=int(os.getenv("ARTICLE_LIMIT", "0")),
                   help="only process the first N articles (0 = all)")
    p.add_argument("--out", type=Path, default=Path(os.getenv("ARTICLES_DIR", "articles")))
    p.add_argument("--scrape-only", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--log-level", default=os.getenv("LOG_LEVEL", "INFO"))
    return p.parse_args(argv)


def write_markdown(docs: list[Document], out: Path, prune: bool) -> None:
    out.mkdir(parents=True, exist_ok=True)
    keep = {d.article.filename for d in docs}
    for d in docs:
        path = out / d.article.filename
        if not path.exists() or path.read_text(encoding="utf-8") != d.markdown:
            path.write_text(d.markdown, encoding="utf-8", newline="\n")
    if prune:  # drop files for articles that were unpublished or renamed
        for stale in out.glob("*.md"):
            if stale.name not in keep:
                stale.unlink()


def chunk_count(docs: list[Document]) -> int:
    return sum(estimate_chunks(count_tokens(d.markdown)) for d in docs)


def run(args: argparse.Namespace) -> int:
    started = time.monotonic()
    summary: dict = {"run_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    articles = fetch_articles(limit=args.limit)
    if not articles:
        log.error("scrape returned no articles; aborting so the store is left untouched")
        return 1
    docs = build_documents(articles)
    full_scrape = args.limit == 0
    write_markdown(docs, args.out, prune=full_scrape)
    summary.update(scraped=len(docs), est_chunks_total=chunk_count(docs))
    log.info("converted %d articles -> %s/ (~%d chunks total)", len(docs), args.out, summary["est_chunks_total"])

    if args.scrape_only:
        return finish(summary, started, args.out, 0)

    api_key = os.getenv("OPENAI_API_KEY") or os.getenv("API_KEY")
    if not api_key:
        log.error("OPENAI_API_KEY (or API_KEY) is not set; use --scrape-only to run without it")
        return 2

    from openai import OpenAI  # imported lazily so --scrape-only works without credentials

    from kbsync.vector_store import VectorStore

    store = VectorStore.resolve(OpenAI(api_key=api_key, max_retries=5),
                                os.getenv("VECTOR_STORE_ID"), os.getenv("VECTOR_STORE_NAME", "optibot-kb"),
                                create=not args.dry_run)
    remote, broken = store.list_files() if store else ([], [])

    # A suspiciously small scrape (API hiccup, partial outage) must not delete half the knowledge base.
    remote_articles = len({f.article_id for f in remote})
    allow_removals = full_scrape and len(docs) >= 0.5 * remote_articles
    if full_scrape and not allow_removals:
        log.warning("scrape has far fewer articles than the store (%d vs %d); skipping removals",
                    len(docs), remote_articles)

    plan = plan_sync({d.article.id: d.content_hash for d in docs}, remote, allow_removals)
    by_id = {d.article.id: d for d in docs}
    to_upload = [by_id[i] for i in plan.added + plan.updated]
    summary.update(vector_store_id=store.id if store else None, **plan.counts())
    log.info("plan: %s, files in store: %d", plan.counts(), len(remote))

    if args.dry_run:
        return finish(summary, started, args.out, 0)

    result = store.upload(to_upload)
    failed = {d.article.id for d, _ in result.failed}
    # Old versions are deleted only when their replacement made it in.
    stale_ids = [fid for aid, fids in plan.stale.items() if aid not in failed for fid in fids] + broken
    deleted = store.delete(stale_ids)

    summary.update(
        failed=len(result.failed),
        files_uploaded=len(result.uploaded),
        est_chunks_uploaded=chunk_count(result.uploaded),
        files_deleted=deleted,
    )
    return finish(summary, started, args.out, 1 if result.failed else 0)


def finish(summary: dict, started: float, out: Path, code: int) -> int:
    summary["duration_s"] = round(time.monotonic() - started, 1)
    summary["exit_code"] = code
    keys = ["scraped", "added", "updated", "skipped", "removed", "failed",
            "files_uploaded", "est_chunks_uploaded", "est_chunks_total", "duration_s"]
    log.info("SUMMARY " + " ".join(f"{k}={summary[k]}" for k in keys if k in summary))
    print(json.dumps(summary), flush=True)
    (out / "last_run.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return code


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(), stream=sys.stdout,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    for noisy in ("httpx", "httpx2", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        return run(args)
    except Exception:
        log.exception("run failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
