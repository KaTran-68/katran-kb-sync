"""Ask OptiBot a question from the terminal: the verbatim system prompt + file search over the store.

    python ask.py "How do I add a YouTube video?"

PROVIDER=gemini (default) uses generate_content with the FileSearch tool;
PROVIDER=openai uses the Responses API with the file_search tool (the
Assistants API was shut down on 2026-08-26).
"""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv

from kbsync.stores import api_key_for, open_store, provider

SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""

# Tried in order; the free Gemini tier often answers 503 "high demand" or 429 for a given model,
# so fall through to the next one instead of failing. CHAT_MODEL (comma-separated) overrides.
DEFAULT_MODELS = {
    "gemini": ["gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.5-flash-lite"],
    "openai": ["gpt-6.3-astra"],
}
FALLBACK_STATUS = {404, 429, 500, 503}


def ask_gemini(question: str, store_name: str, model: str) -> tuple[str, list[str]]:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key_for("gemini"))  # no long retries: fall back to the next model
    response = client.models.generate_content(
        model=model,
        contents=question,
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


def ask_openai(question: str, store_id: str, model: str) -> tuple[str, list[str]]:
    from openai import OpenAI

    client = OpenAI(api_key=api_key_for("openai"))
    response = client.responses.create(
        model=model,
        instructions=SYSTEM_PROMPT,
        input=question,
        tools=[{"type": "file_search", "vector_store_ids": [store_id], "max_num_results": 8}],
    )
    sources = []
    for item in response.output:
        for part in getattr(item, "content", None) or []:
            for ann in getattr(part, "annotations", None) or []:
                if getattr(ann, "filename", None) and ann.filename not in sources:
                    sources.append(ann.filename)
    return response.output_text, sources


def ask(question: str) -> str:
    load_dotenv()
    name = provider()
    store = open_store(create=False)
    if store is None:
        sys.exit("no vector store yet: run `python main.py` first")
    models = [m.strip() for m in os.getenv("CHAT_MODEL", "").split(",") if m.strip()] or DEFAULT_MODELS[name]
    answer_fn = ask_gemini if name == "gemini" else ask_openai
    for i, model in enumerate(models):
        try:
            answer, sources = answer_fn(question, store.id, model)
            break
        except Exception as exc:
            status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
            if status not in FALLBACK_STATUS or i == len(models) - 1:
                raise
            print(f"[{model} unavailable ({status}), trying {models[i + 1]}]", file=sys.stderr)
    footer = f"\n\n[{name}/{model} retrieved: " + ", ".join(sources) + "]" if sources else ""
    return answer + footer


if __name__ == "__main__":
    print(ask(" ".join(sys.argv[1:]) or "How do I add a YouTube video?"))
