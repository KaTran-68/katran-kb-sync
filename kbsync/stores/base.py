"""Provider-independent part of a vector store: parallel upload/delete with per-file error handling."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from ..delta import RemoteFile
from ..zendesk import Document

log = logging.getLogger(__name__)

INDEX_TIMEOUT_S = 300      # one small Markdown file should index in seconds
STUCK_AFTER_S = 3600       # a pending file older than this is left over from a dead run


@dataclass
class UploadResult:
    uploaded: list[Document]
    failed: list[tuple[Document, str]]


def file_attributes(doc: Document) -> dict[str, str | int]:
    """Metadata stored next to every file; `article_id` + `content_hash` are what delta detection reads back."""
    a = doc.article
    return {
        "article_id": a.id,
        "content_hash": doc.content_hash,
        "url": a.url[:512],
        "title": a.title[:512],
        "updated_at": int(a.updated_at.timestamp()),
    }


class Store(ABC):
    provider: str

    def __init__(self, store_id: str, workers: int):
        self.id = store_id
        self.workers = workers

    @abstractmethod
    def list_files(self) -> tuple[list[RemoteFile], list[str]]:
        """Return (indexed files carrying our attributes, ids of our files that failed or got stuck)."""

    @abstractmethod
    def _upload_one(self, doc: Document) -> None:
        """Upload and index one document; raise on failure and leave nothing behind."""

    @abstractmethod
    def _delete_file(self, file_id: str) -> None:
        """Delete one file; must be a no-op if it is already gone."""

    def _raw_stats(self) -> dict[str, int]:
        return {}

    def stats(self) -> dict[str, int]:
        """What the service itself reports for the store (indexed/pending/failed files, bytes).

        Neither API exposes chunk counts, so this is the provider-side check on the file count.
        Never fails the run: a stats hiccup only costs a log line.
        """
        try:
            return {k: int(v or 0) for k, v in self._raw_stats().items()}
        except Exception as exc:
            log.warning("could not read store stats: %s", exc)
            return {}

    def upload(self, docs: list[Document]) -> UploadResult:
        result = UploadResult([], [])
        if not docs:
            return result
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = {pool.submit(self._upload_one, d): d for d in docs}
            for fut in as_completed(futures):
                doc = futures[fut]
                try:
                    fut.result()
                    result.uploaded.append(doc)
                except Exception as exc:  # keep going; one bad file must not sink the run
                    result.failed.append((doc, str(exc)))
                    log.error("upload failed for %s: %s", doc.article.filename, exc)
                done = len(result.uploaded) + len(result.failed)
                if done % 50 == 0 or done == len(docs):
                    log.info("upload progress %d/%d (failed %d)", done, len(docs), len(result.failed))
        return result

    def delete(self, file_ids: list[str]) -> int:
        if not file_ids:
            return 0
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            list(pool.map(self._delete_file, file_ids))
        return len(file_ids)
