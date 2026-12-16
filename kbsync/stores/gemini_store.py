"""Google Gemini File Search backend (fileSearchStores + documents)."""

from __future__ import annotations

import io
import logging
import time

from google import genai
from google.genai import errors, types

from ..chunking import CHUNK_OVERLAP_TOKENS, MAX_CHUNK_TOKENS
from ..delta import RemoteFile
from ..zendesk import Document
from .base import INDEX_TIMEOUT_S, STUCK_AFTER_S, Store, file_attributes

log = logging.getLogger(__name__)

CHUNKING_CONFIG = {
    "white_space_config": {
        "max_tokens_per_chunk": MAX_CHUNK_TOKENS,
        "max_overlap_tokens": CHUNK_OVERLAP_TOKENS,
    }
}


def make_client(api_key: str) -> genai.Client:
    # The free tier rate-limits bursts; back off on 429/5xx instead of failing the file.
    retry = types.HttpRetryOptions(attempts=6, initial_delay=2, max_delay=60,
                                   http_status_codes=[408, 429, 500, 502, 503, 504])
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(retry_options=retry))


def _metadata(doc: Document) -> list[dict]:
    out = []
    for key, value in file_attributes(doc).items():
        out.append({"key": key, "numeric_value": value} if isinstance(value, int)
                   else {"key": key, "string_value": value})
    return out


def _read_metadata(document: types.Document) -> dict[str, str]:
    values = {}
    for m in document.custom_metadata or []:
        values[m.key] = m.string_value if m.string_value is not None else m.numeric_value
    return values


class GeminiStore(Store):
    provider = "gemini"

    def __init__(self, client: genai.Client, store_name: str, workers: int = 4):
        super().__init__(store_name, workers)
        self.client = client

    @classmethod
    def resolve(cls, api_key: str, store_id: str | None, name: str, create: bool = True) -> "GeminiStore | None":
        """Use the given store name (fileSearchStores/...), else find one by display name, else create it."""
        client = make_client(api_key)
        if store_id:
            return cls(client, store_id)
        for store in client.file_search_stores.list():
            if store.display_name == name:
                log.info("using existing file search store %s (%s)", store.name, name)
                return cls(client, store.name)
        if not create:
            return None
        store = client.file_search_stores.create(config={"display_name": name})
        log.info("created file search store %s (%s); set VECTOR_STORE_ID=%s to pin it", store.name, name, store.name)
        return cls(client, store.name)

    def _raw_stats(self) -> dict[str, int]:
        s = self.client.file_search_stores.get(name=self.id)
        return {"store_files_indexed": s.active_documents_count, "store_files_pending": s.pending_documents_count,
                "store_files_failed": s.failed_documents_count, "store_bytes": s.size_bytes}

    def list_files(self) -> tuple[list[RemoteFile], list[str]]:
        good, broken = [], []
        now = time.time()
        for d in self.client.file_search_stores.documents.list(parent=self.id, config={"page_size": 20}):
            meta = _read_metadata(d)
            if "article_id" not in meta:
                continue  # not ours: leave it alone
            created = int(d.create_time.timestamp()) if d.create_time else 0
            state = d.state.name if d.state else ""
            if state == "STATE_ACTIVE" and "content_hash" in meta:
                good.append(RemoteFile(d.name, str(meta["article_id"]), str(meta["content_hash"]), created))
            elif state == "STATE_FAILED" or now - created > STUCK_AFTER_S:
                broken.append(d.name)
        return good, broken

    def _upload_one(self, doc: Document) -> None:
        op = self.client.file_search_stores.upload_to_file_search_store(
            file_search_store_name=self.id,
            file=io.BytesIO(doc.markdown.encode("utf-8")),
            config={
                "display_name": doc.article.filename,
                "mime_type": "text/markdown",
                "custom_metadata": _metadata(doc),
                "chunking_config": CHUNKING_CONFIG,
            },
        )
        deadline = time.monotonic() + INDEX_TIMEOUT_S
        while not op.done:
            if time.monotonic() > deadline:
                raise TimeoutError(f"indexing did not finish within {INDEX_TIMEOUT_S}s")
            time.sleep(2)
            op = self.client.operations.get(op)
        if op.error:
            raise RuntimeError(f"indexing failed: {op.error}")
        document_name = getattr(op.response, "document_name", None)
        if document_name:
            state = self.client.file_search_stores.documents.get(name=document_name).state
            if state and state.name == "STATE_FAILED":
                self._delete_file(document_name)
                raise RuntimeError("indexing failed: document state STATE_FAILED")

    def _delete_file(self, file_id: str) -> None:
        try:
            self.client.file_search_stores.documents.delete(name=file_id, config={"force": True})
        except errors.ClientError as exc:
            if exc.code != 404:
                raise
