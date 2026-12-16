"""Chunking strategy shared by the uploader and the logs.

OpenAI's vector store does the actual splitting server-side but does not
report how many chunks it produced, so we count tokens locally with the same
sliding-window parameters to log an (estimated) chunk count.
"""

from __future__ import annotations

import math
from functools import lru_cache

# Support articles are short, step-by-step guides. ~600-token chunks keep one
# procedure (a heading plus its steps) together, while the 100-token overlap stops
# a step from being cut off from the sentence that introduces it.
MAX_CHUNK_TOKENS = 600
CHUNK_OVERLAP_TOKENS = 100

CHUNKING_STRATEGY = {
    "type": "static",
    "static": {"max_chunk_size_tokens": MAX_CHUNK_TOKENS, "chunk_overlap_tokens": CHUNK_OVERLAP_TOKENS},
}


@lru_cache(maxsize=1)
def _encoder():
    import tiktoken

    return tiktoken.get_encoding("o200k_base")


def count_tokens(text: str) -> int:
    return len(_encoder().encode(text))


def estimate_chunks(tokens: int, size: int = MAX_CHUNK_TOKENS, overlap: int = CHUNK_OVERLAP_TOKENS) -> int:
    """Number of windows of `size` tokens advancing by `size - overlap`."""
    if tokens <= 0:
        return 0
    if tokens <= size:
        return 1
    return 1 + math.ceil((tokens - size) / (size - overlap))
