from datetime import datetime, timezone

import pytest

from kbsync import stores
from kbsync.stores.base import file_attributes
from kbsync.zendesk import Article, Document


def _doc():
    a = Article("42", "Add a Video", "https://support.optisigns.com/hc/en-us/articles/42",
                datetime(2026, 1, 1, tzinfo=timezone.utc), (), "<p>Body</p>")
    return Document(a, a.to_markdown())


def test_attributes_carry_what_delta_detection_reads_back():
    attrs = file_attributes(_doc())
    assert attrs["article_id"] == "42"
    assert attrs["content_hash"] == _doc().content_hash
    assert isinstance(attrs["updated_at"], int)


def test_gemini_metadata_round_trip():
    from google.genai import types

    from kbsync.stores.gemini_store import _metadata, _read_metadata

    meta = [types.CustomMetadata(**m) for m in _metadata(_doc())]
    back = _read_metadata(types.Document(name="d", custom_metadata=meta))
    assert back["article_id"] == "42" and back["content_hash"] == _doc().content_hash


def test_provider_and_key_selection(monkeypatch):
    for v in ("PROVIDER", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "API_KEY"):
        monkeypatch.delenv(v, raising=False)
    assert stores.provider() == "gemini"
    monkeypatch.setenv("API_KEY", "generic")
    assert stores.api_key_for("gemini") == "generic"
    monkeypatch.setenv("PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "oa")
    assert stores.provider() == "openai" and stores.api_key_for("openai") == "oa"
    monkeypatch.setenv("PROVIDER", "bogus")
    with pytest.raises(ValueError):
        stores.provider()


def test_missing_key_is_a_clear_error(monkeypatch):
    for v in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "API_KEY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("PROVIDER", "gemini")
    with pytest.raises(PermissionError, match="GEMINI_API_KEY"):
        stores.open_store()


def test_pasted_key_quotes_and_whitespace_are_ignored(monkeypatch):
    for v in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("API_KEY", '  "AIza-test-key"\r\n')
    assert stores.api_key_for("gemini") == "AIza-test-key"
    monkeypatch.setenv("API_KEY", "   ")
    assert stores.api_key_for("gemini") is None


def test_store_stats_come_from_the_service_and_never_fail_the_run():
    from types import SimpleNamespace

    from kbsync.stores.gemini_store import GeminiStore

    reported = SimpleNamespace(active_documents_count=399, pending_documents_count=None,
                               failed_documents_count=0, size_bytes="2345678")
    client = SimpleNamespace(file_search_stores=SimpleNamespace(get=lambda name: reported))
    assert GeminiStore(client, "fileSearchStores/x").stats() == {
        "store_files_indexed": 399, "store_files_pending": 0, "store_files_failed": 0, "store_bytes": 2345678}

    def boom(name):
        raise RuntimeError("503 high demand")

    client.file_search_stores.get = boom
    assert GeminiStore(client, "fileSearchStores/x").stats() == {}
