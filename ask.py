"""Ask OptiBot a question from the terminal (Responses API + file_search over the vector store).

    python ask.py "How do I add a YouTube video?"

The Assistants API was shut down on 2026-08-26, so the assistant is the same
system prompt + file_search tool used in the Playground, called via the Responses API.
"""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv
from openai import OpenAI

from kbsync.vector_store import VectorStore

SYSTEM_PROMPT = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""


def ask(question: str) -> str:
    load_dotenv()
    api_key, model = os.getenv("OPENAI_API_KEY") or os.getenv("API_KEY"), os.getenv("OPENAI_MODEL")
    if not api_key or not model:
        sys.exit("set OPENAI_API_KEY and OPENAI_MODEL in .env")
    client = OpenAI(api_key=api_key)
    # Same lookup as main.py: pinned id, else the store named VECTOR_STORE_NAME.
    store = VectorStore.resolve(client, os.getenv("VECTOR_STORE_ID"), os.getenv("VECTOR_STORE_NAME", "optibot-kb")).id
    response = client.responses.create(
        model=model,
        instructions=SYSTEM_PROMPT,
        input=question,
        tools=[{"type": "file_search", "vector_store_ids": [store], "max_num_results": 8}],
        include=["file_search_call.results"],
    )
    sources = []
    for item in response.output:
        for part in getattr(item, "content", None) or []:
            for ann in getattr(part, "annotations", None) or []:
                if getattr(ann, "filename", None) and ann.filename not in sources:
                    sources.append(ann.filename)
    footer = "\n\n[retrieved from: " + ", ".join(sources) + "]" if sources else ""
    return response.output_text + footer


if __name__ == "__main__":
    print(ask(" ".join(sys.argv[1:]) or "How do I add a YouTube video?"))
