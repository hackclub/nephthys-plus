# Sentence embeddings for semantic search, via fastembed (the same bge model the
# local classifiers in Nephthys use). If fastembed is missing or KB_EMBEDDINGS is
# off, everything here returns None and search falls back to full-text only.
import asyncio
import logging
import threading
from collections.abc import Callable
from typing import Any

import numpy as np

from knowledge import config

# bge models expect this prefix on short queries matched against passages
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
ANSWER_CHARS = 600

_lock = threading.Lock()
_model: Any = None
_failed = False
# A host app that runs the knowledge base in-process can hand over its own copy
# of the model, so the same ~500 MB isn't loaded twice
_loader: Callable[[], Any] | None = None


def share_loader(loader: Callable[[], Any]) -> None:
    global _loader
    _loader = loader


def _load() -> Any:
    global _model, _failed
    if not config.EMBEDDINGS or _failed:
        return None
    with _lock:
        if _model is None and not _failed:
            try:
                if _loader:
                    _model = _loader()
                else:
                    from fastembed import TextEmbedding  # pyright: ignore[reportMissingImports]

                    _model = TextEmbedding(
                        config.EMBED_MODEL, cache_dir=config.EMBED_CACHE, threads=1
                    )
                logging.info(f"Loaded embedding model {config.EMBED_MODEL}")
            except Exception:
                logging.error(
                    "Embeddings unavailable, using full-text search only",
                    exc_info=True,
                )
                _failed = True
    return _model


def model_name() -> str | None:
    return config.EMBED_MODEL if _load() is not None else None


def entry_text(question: str, answer: str) -> str:
    return f"{question}\n{answer[:ANSWER_CHARS]}"


def _embed_sync(texts: list[str]) -> np.ndarray | None:
    model = _load()
    if model is None or not texts:
        return None
    vectors = np.array(list(model.embed(texts)), dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.maximum(norms, 1e-12)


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


async def warm_up() -> None:
    await asyncio.to_thread(_load)
