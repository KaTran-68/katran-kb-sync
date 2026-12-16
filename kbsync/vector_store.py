"""Thin wrapper around the OpenAI Vector Store API (upload, list, delete)."""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

import openai
from openai import OpenAI

from .chunking import CHUNKING_STRATEGY
from .delta import RemoteFile
from .zendesk import Document

log = logging.getLogger(__name__)

INDEX_TIMEOUT_S = 300      # one small Markdown file should index in seconds
STUCK_AFTER_S = 3600       # an in_progress file older than this is left over from a dead run


@dataclass
class UploadResult:
    uploaded: list[Document]
    failed: list[tuple[Document, str]]


class VectorStore:
    def __init__(self, client: OpenAI, vector_store_id: str, workers: int = 8):
        self.client = client
        self.id = vector_store_id
        self.workers = workers

    @classmethod
    def resolve(cls, client: OpenAI, vector_store_id: str | None, name: str,
                create: bool = True) -> "VectorStore | None":
        """Use the given id, else find a store by name, else create it (so a first run needs no manual setup)."""
        if vector_store_id:
            return cls(client, vector_store_id)
        for vs in client.vector_stores.list(limit=100):
            if vs.name == name:
                log.info("using existing vector store %s (%s)", vs.id, name)
                return cls(client, vs.id)
        if not create:
            return None
        vs = client.vector_stores.create(name=name)
        log.info("created vector store %s (%s); set VECTOR_STORE_ID=%s to pin it", vs.id, name, vs.id)
        return cls(client, vs.id)

    # ------------------------------------------------------------------ read
    def list_files(self) -> tuple[list[RemoteFile], list[str]]:
        """Return (indexed files with our attributes, ids of our files that failed or got stuck indexing).

        Files without our attributes (e.g. added by hand) are left alone.
        """
        good, broken = [], []
        now = time.time()
        for f in self.client.vector_stores.files.list(vector_store_id=self.id, limit=100):
            attrs = f.attributes or {}
            if "article_id" not in attrs:
                continue
            if f.status == "completed" and "content_hash" in attrs:
                good.append(RemoteFile(f.id, str(attrs["article_id"]), str(attrs["content_hash"]), f.created_at))
            elif f.status in ("failed", "cancelled") or now - f.created_at > STUCK_AFTER_S:
                broken.append(f.id)
        return good, broken

    # ----------------------------------------------------------------- write
    def _upload_one(self, doc: Document) -> None:
        a = doc.article
        uploaded = self.client.files.create(
            file=(a.filename, doc.markdown.encode("utf-8"), "text/markdown"),
            purpose="assistants",
        )
        try:
            vs_file = self.client.vector_stores.files.create_and_poll(
                file_id=uploaded.id,
                vector_store_id=self.id,
                attributes={
                    "article_id": a.id,
                    "content_hash": doc.content_hash,
                    "url": a.url[:512],
                    "title": a.title[:512],
                    "updated_at": int(a.updated_at.timestamp()),
                },
                chunking_strategy=CHUNKING_STRATEGY,
                max_wait_seconds=INDEX_TIMEOUT_S,
            )
        except Exception:
            self._delete_file(uploaded.id)  # don't leave an orphan in file storage
            raise
        if vs_file.status != "completed":
            self._delete_file(uploaded.id)
            error = getattr(vs_file.last_error, "message", vs_file.status)
            raise RuntimeError(f"indexing {vs_file.status}: {error}")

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
                    log.debug("uploaded %s", doc.article.filename)
                except Exception as exc:  # keep going; one bad file must not sink the run
                    result.failed.append((doc, str(exc)))
                    log.error("upload failed for %s: %s", doc.article.filename, exc)
                done = len(result.uploaded) + len(result.failed)
                if done % 50 == 0 or done == len(docs):
                    log.info("upload progress %d/%d (failed %d)", done, len(docs), len(result.failed))
        return result

    def _delete_file(self, file_id: str) -> None:
        for call in (lambda: self.client.vector_stores.files.delete(file_id, vector_store_id=self.id),
                     lambda: self.client.files.delete(file_id)):
            try:
                call()
            except openai.NotFoundError:
                pass

    def delete(self, file_ids: list[str]) -> int:
        if not file_ids:
            return 0
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            list(pool.map(self._delete_file, file_ids))
        return len(file_ids)
