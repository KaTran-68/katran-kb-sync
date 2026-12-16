"""Vector store backends. Pick one with PROVIDER=gemini (default) or PROVIDER=openai."""

from __future__ import annotations

import hashlib
import logging
import os

from .base import Store, UploadResult

__all__ = ["Store", "UploadResult", "api_key_for", "open_store", "provider"]

log = logging.getLogger(__name__)
_ID_PREFIX = {"gemini": "fileSearchStores/", "openai": "vs_"}

_KEY_VARS = {
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY", "API_KEY"),
    "openai": ("OPENAI_API_KEY", "API_KEY"),
}


def provider() -> str:
    name = os.getenv("PROVIDER", "gemini").strip().lower()
    if name not in _KEY_VARS:
        raise ValueError(f"PROVIDER must be one of {sorted(_KEY_VARS)}, got {name!r}")
    return name


def api_key_for(name: str) -> str | None:
    """First non-empty key variable for the provider (the generic API_KEY works for both).

    Surrounding whitespace and quotes are dropped: a key pasted into a CI secret
    prompt as "AIza..." or with a trailing newline is otherwise rejected as invalid.
    """
    for var in _KEY_VARS[name]:
        value = (os.getenv(var) or "").strip().strip("\"'").strip()
        if value:
            return value
    return None


def key_fingerprint(key: str) -> str:
    """Safe-to-log identity of a key (length + truncated hash) to compare CI secrets with a local .env."""
    return f"len={len(key)} sha256={hashlib.sha256(key.encode()).hexdigest()[:8]}"


def open_store(create: bool = True) -> Store | None:
    """Resolve the configured store; returns None only when create=False and it doesn't exist yet."""
    name = provider()
    key = api_key_for(name)
    if not key:
        raise PermissionError(f"no API key: set one of {', '.join(_KEY_VARS[name])}")
    log.info("provider=%s api key %s", name, key_fingerprint(key))
    store_id = os.getenv("VECTOR_STORE_ID") or None
    if store_id and not store_id.startswith(_ID_PREFIX[name]):
        log.warning("ignoring VECTOR_STORE_ID=%s: not a %s store id", store_id, name)
        store_id = None
    display_name = os.getenv("VECTOR_STORE_NAME", "optibot-kb")
    # Imported lazily so --scrape-only and the other provider need no SDK/credentials.
    if name == "gemini":
        from .gemini_store import GeminiStore

        return GeminiStore.resolve(key, store_id, display_name, create)
    from .openai_store import OpenAIStore

    return OpenAIStore.resolve(key, store_id, display_name, create)
