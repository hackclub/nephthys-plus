# Sentence embeddings for semantic search, from Hack Club AI (or any
# OpenAI-compatible API). Without a key, with KB_EMBEDDINGS off, or if the API
# fails, everything here returns None and search falls back to full-text only.
import asyncio
import logging
from typing import Any

import numpy as np
from openai import OpenAI
from openai import OpenAIError

from knowledge import config

# bge models expect this prefix on short queries matched against passages
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
ANSWER_CHARS = 600
# The bge models stop at 512 tokens
MAX_CHARS = 1500
BATCH = 64

_client: Any = None


def _api() -> Any:
    global _client
    if _client is None and config.AI_API_KEY:
        _client = OpenAI(
            api_key=config.AI_API_KEY,
            base_url=config.AI_BASE_URL,
            timeout=8,
            max_retries=1,
        )
    return _client


def vectors(texts: list[str], model: str) -> np.ndarray | None:
    client = _api()
    if client is None or not texts:
        return None
    rows: list[list[float]] = []
    try:
        for start in range(0, len(texts), BATCH):
            response = client.with_options(
                timeout=15 if len(texts) == 1 else 120
            ).embeddings.create(
                model=model.lower(),
                input=[t[:MAX_CHARS] for t in texts[start : start + BATCH]],
                encoding_format="float",
            )
            rows += [d.embedding for d in sorted(response.data, key=lambda d: d.index)]
    except (OpenAIError, ValueError) as e:
        logging.error(f"Embedding request failed: {e}")
        return None
    matrix = np.array(rows, dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.maximum(norms, 1e-12)


def model_name() -> str | None:
    return config.EMBED_MODEL if config.EMBEDDINGS and _api() else None


def entry_text(question: str, answer: str) -> str:
    return f"{question}\n{answer[:ANSWER_CHARS]}"


def _embed_sync(texts: list[str]) -> np.ndarray | None:
    if not config.EMBEDDINGS:
        return None
    return vectors(texts, config.EMBED_MODEL)


async def embed_entries(pairs: list[tuple[str, str]]) -> list[list[float]] | None:
    texts = [entry_text(q, a) for q, a in pairs]
    vectors = await asyncio.to_thread(_embed_sync, texts)
    return None if vectors is None else vectors.tolist()


async def embed_texts(texts: list[str]) -> np.ndarray | None:
    """Plain texts, no prefix: for comparing one question with another."""
    return await asyncio.to_thread(_embed_sync, texts)


async def embed_query(query: str) -> np.ndarray | None:
    vectors = await asyncio.to_thread(_embed_sync, [QUERY_PREFIX + query])
    return None if vectors is None else vectors[0]
