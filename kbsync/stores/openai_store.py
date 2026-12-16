"""OpenAI Vector Store backend (Files API + vector_stores.files)."""

from __future__ import annotations

import logging
import time

import openai
from openai import OpenAI

from ..chunking import CHUNK_OVERLAP_TOKENS, MAX_CHUNK_TOKENS
from ..delta import RemoteFile
from ..zendesk import Document
from .base import INDEX_TIMEOUT_S, STUCK_AFTER_S, Store, file_attributes

log = logging.getLogger(__name__)

CHUNKING_STRATEGY = {
    "type": "static",
    "static": {"max_chunk_size_tokens": MAX_CHUNK_TOKENS, "chunk_overlap_tokens": CHUNK_OVERLAP_TOKENS},
}


class OpenAIStore(Store):
    provider = "openai"

    def __init__(self, client: OpenAI, store_id: str, workers: int = 8):
        super().__init__(store_id, workers)
        self.client = client

    @classmethod
    def resolve(cls, api_key: str, store_id: str | None, name: str, create: bool = True) -> "OpenAIStore | None":
        """Use the given id, else find a store by name, else create it (so a first run needs no manual setup)."""
        client = OpenAI(api_key=api_key, max_retries=5)
        if store_id:
            return cls(client, store_id)
        for vs in client.vector_stores.list(limit=100):
            if vs.name == name:
                log.info("using existing vector store %s (%s)", vs.id, name)
                return cls(client, vs.id)
        if not create:
            return None
        vs = client.vector_stores.create(name=name)
        log.info("created vector store %s (%s); set VECTOR_STORE_ID=%s to pin it", vs.id, name, vs.id)
        return cls(client, vs.id)

    def _raw_stats(self) -> dict[str, int]:
        vs = self.client.vector_stores.retrieve(self.id)
        c = vs.file_counts
        return {"store_files_indexed": c.completed, "store_files_pending": c.in_progress,
                "store_files_failed": c.failed + c.cancelled, "store_bytes": vs.usage_bytes}

    def list_files(self) -> tuple[list[RemoteFile], list[str]]:
        good, broken = [], []
        now = time.time()
        for f in self.client.vector_stores.files.list(vector_store_id=self.id, limit=100):
            attrs = f.attributes or {}
            if "article_id" not in attrs:
                continue  # not ours (e.g. added by hand): leave it alone
            if f.status == "completed" and "content_hash" in attrs:
                good.append(RemoteFile(f.id, str(attrs["article_id"]), str(attrs["content_hash"]), f.created_at))
            elif f.status in ("failed", "cancelled") or now - f.created_at > STUCK_AFTER_S:
                broken.append(f.id)
        return good, broken

    def _upload_one(self, doc: Document) -> None:
        uploaded = self.client.files.create(
            file=(doc.article.filename, doc.markdown.encode("utf-8"), "text/markdown"),
            purpose="assistants",
        )
        try:
            vs_file = self.client.vector_stores.files.create_and_poll(
                file_id=uploaded.id,
                vector_store_id=self.id,
                attributes=file_attributes(doc),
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

    def _delete_file(self, file_id: str) -> None:
        for call in (lambda: self.client.vector_stores.files.delete(file_id, vector_store_id=self.id),
                     lambda: self.client.files.delete(file_id)):
            try:
                call()
            except openai.NotFoundError:
                pass
