"""Ask OptiBot a question from the terminal: the verbatim system prompt + file search over the store.

    python ask.py "How do I add a YouTube video?"

PROVIDER=gemini (default) uses generate_content with the FileSearch tool;
PROVIDER=openai uses the Responses API with the file_search tool (the
Assistants API was shut down on 2026-08-26).
"""

from __future__ import annotations

import logging
import os
import sys
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

from kbsync.stores import api_key_for, open_store, provider

log = logging.getLogger("ask")

SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""

# Tried in order; the free Gemini tier often answers 503 "high demand" or 429 for a given model,
# so fall through to the next one instead of failing. CHAT_MODEL (comma-separated) overrides.
DEFAULT_MODELS = {
    "gemini": ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash"],
    "openai": ["gpt-6.3-astra"],
}
FALLBACK_STATUS = {404, 408, 429, 500, 503, 504}
MAX_HISTORY_TURNS = 6      # earlier messages sent with a question, so follow-ups keep their context
MAX_TURN_CHARS = 4000
MODEL_TIMEOUT_S = int(os.getenv("CHAT_TIMEOUT_S", "30"))
ROUNDS = 2            # overload is bursty: one more pass over the chain usually finds a free model


Turn = tuple[str, str]  # ("user" | "assistant", text)


def clean_history(raw) -> list[Turn]:
    """Validate client-sent history: the last few {role, text} turns, each trimmed. Raises ValueError."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("history must be a list")
    turns = []
    for item in raw[-MAX_HISTORY_TURNS:]:
        if not isinstance(item, dict) or item.get("role") not in ("user", "assistant"):
            raise ValueError("history items must be {role: user|assistant, text}")
        text = str(item.get("text", "")).strip()[:MAX_TURN_CHARS]
        if text:
            turns.append((item["role"], text))
    return turns


def ask_gemini(question: str, store_name: str, model: str, history: list[Turn] = ()) -> tuple[str, list[str]]:
    from google import genai
    from google.genai import types

    # No retries and a hard timeout: on a busy free tier it's faster to fall back to the next model.
    client = genai.Client(api_key=api_key_for("gemini"),
                          http_options=types.HttpOptions(timeout=MODEL_TIMEOUT_S * 1000))
    response = client.models.generate_content(
        model=model,
        contents=[types.Content(role="model" if role == "assistant" else "user", parts=[types.Part(text=text)])
                  for role, text in [*history, ("user", question)]],
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[types.Tool(file_search=types.FileSearch(file_search_store_names=[store_name]))],
        ),
    )
    sources = []
    grounding = response.candidates[0].grounding_metadata if response.candidates else None
    for chunk in (grounding.grounding_chunks or []) if grounding else []:
        ctx = chunk.retrieved_context
        if ctx and ctx.title and ctx.title not in sources:
            sources.append(ctx.title)
    return response.text or "", sources


def ask_openai(question: str, store_id: str, model: str, history: list[Turn] = ()) -> tuple[str, list[str]]:
    from openai import OpenAI

    client = OpenAI(api_key=api_key_for("openai"), timeout=MODEL_TIMEOUT_S, max_retries=1)
    response = client.responses.create(
        model=model,
        instructions=SYSTEM_PROMPT,
        input=[{"role": role, "content": text} for role, text in [*history, ("user", question)]],
        tools=[{"type": "file_search", "vector_store_ids": [store_id], "max_num_results": 8}],
    )
    sources = []
    for item in response.output:
        for part in getattr(item, "content", None) or []:
            for ann in getattr(part, "annotations", None) or []:
                if getattr(ann, "filename", None) and ann.filename not in sources:
                    sources.append(ann.filename)
    return response.output_text, sources


class ModelsBusy(RuntimeError):
    """Every model in the chain was overloaded or rate-limited."""


@dataclass
class Answer:
    text: str
    sources: list[dict]   # [{"title": ..., "url": ...}] of retrieved articles
    model: str
    provider: str


ARTICLES_DIR = Path(os.getenv("ARTICLES_DIR", Path(__file__).parent / "articles"))
ARTICLE_URL = "https://support.optisigns.com/hc/en-us/articles/{id}"


def source_link(filename: str) -> dict:
    """Map an uploaded file name (<id>-<slug>.md) back to the help-center article."""
    article_id = filename.split("-", 1)[0]
    title = filename.removesuffix(".md").split("-", 1)[-1].replace("-", " ").capitalize()
    url = ARTICLE_URL.format(id=article_id)
    path = ARTICLES_DIR / filename
    if path.exists():
        lines = path.read_text(encoding="utf-8").split("\n", 4)
        title = lines[0].removeprefix("# ").strip() or title
        # Same "Article URL:" line the model cites, so chip and answer agree.
        url = next((ln.removeprefix("Article URL:").strip() for ln in lines if ln.startswith("Article URL:")), url)
    return {"title": title, "url": url}


def _is_timeout(exc: BaseException) -> bool:
    while exc is not None:
        if "timeout" in type(exc).__name__.lower():
            return True
        exc = exc.__cause__ or exc.__context__
    return False


@lru_cache(maxsize=1)
def _store_id() -> str:
    store = open_store(create=False)
    if store is None:
        raise RuntimeError("no vector store yet: run `python main.py` first")
    return store.id


def answer(question: str, history: list[Turn] = ()) -> Answer:
    load_dotenv()
    name = provider()
    models = [m.strip() for m in os.getenv("CHAT_MODEL", "").split(",") if m.strip()] or DEFAULT_MODELS[name]
    answer_fn = ask_gemini if name == "gemini" else ask_openai
    last_exc: Exception | None = None
    for round_no in range(ROUNDS):
        if round_no:
            time.sleep(3)
        for model in models:
            try:
                text, files = answer_fn(question, _store_id(), model, list(history))
                return Answer(text, [source_link(f) for f in files], model, name)
            except Exception as exc:
                status = 408 if _is_timeout(exc) else getattr(exc, "code", None) or getattr(exc, "status_code", None)
                if status not in FALLBACK_STATUS:
                    raise
                log.warning("%s unavailable (%s), trying the next model", model, status)
                last_exc = exc
    raise ModelsBusy(f"all models busy after {ROUNDS} rounds") from last_exc


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.WARNING, format="[%(message)s]")
    try:
        result = answer(" ".join(argv) or "How do I add a YouTube video?")
    except (PermissionError, ValueError) as exc:   # no API key, bad PROVIDER
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ModelsBusy:
        print("error: every model is busy right now (free tier overload); try again in a minute.", file=sys.stderr)
        return 1
    except RuntimeError as exc:             # e.g. no store yet
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(result.text)
    if result.sources:
        print(f"\n[{result.provider}/{result.model}] retrieved:")
        for src in result.sources:
            print(f"  - {src['title']}: {src['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
