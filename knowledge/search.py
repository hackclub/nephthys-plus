# Hybrid search: semantic similarity (bge embeddings, cosine) and Postgres
# full-text search, merged with reciprocal rank fusion. Either half works alone,
# so search still answers when embeddings are off.
#
# Embeddings are kept in memory per space and reloaded when that space's entries
# change (checked with one cheap query per search), so several replicas stay in
# step without any pub/sub.
import asyncio
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from typing import Any

import numpy as np

from knowledge import embed
from knowledge.tables import Entry

RRF_K = 60
CANDIDATES = 50


@dataclass
class _SpaceVectors:
    fingerprint: tuple[int, datetime | None]
    model: str
    ids: np.ndarray
    matrix: np.ndarray
    internal: np.ndarray


_cache: dict[int, _SpaceVectors] = {}
_locks: dict[int, asyncio.Lock] = {}


@dataclass
class Hit:
    entry: dict[str, Any]
    score: float
    similarity: float | None = None
    matched_by: list[str] = field(default_factory=list)


def rrf(rankings: list[list[int]], k: int = RRF_K) -> dict[int, float]:
    """Reciprocal rank fusion: each ranking adds 1 / (k + rank) for an id."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, entry_id in enumerate(ranking, start=1):
            scores[entry_id] = scores.get(entry_id, 0.0) + 1.0 / (k + rank)
    return scores


async def _fingerprint(space_id: int) -> tuple[int, datetime | None]:
    rows = await Entry.raw(
        "SELECT count(*) AS n, max(updated_at) AS changed FROM kb_entry "
        "WHERE space_id = {}",
        space_id,
    )
    return rows[0]["n"], rows[0]["changed"]


async def _space_vectors(space_id: int, model: str) -> _SpaceVectors | None:
    lock = _locks.setdefault(space_id, asyncio.Lock())
    async with lock:
        fingerprint = await _fingerprint(space_id)
        cached = _cache.get(space_id)
        if cached and cached.fingerprint == fingerprint and cached.model == model:
            return cached
        rows = await Entry.raw(
            "SELECT id, embedding, visibility FROM kb_entry WHERE space_id = {} "
            "AND status = 'approved' AND embedding IS NOT NULL AND embed_model = {}",
            space_id,
            model,
        )
        if not rows:
            _cache.pop(space_id, None)
            return None
        vectors = _SpaceVectors(
            fingerprint=fingerprint,
            model=model,
            ids=np.array([r["id"] for r in rows], dtype=np.int64),
            matrix=np.array([r["embedding"] for r in rows], dtype=np.float32),
            internal=np.array([r["visibility"] == "internal" for r in rows]),
        )
        _cache[space_id] = vectors
        return vectors


async def _vector_ranking(
    space_ids: list[int],
    internal_ids: list[int],
    query_vector: np.ndarray,
    model: str,
) -> tuple[list[int], dict[int, float]]:
    ids: list[np.ndarray] = []
    sims: list[np.ndarray] = []
    for space_id in space_ids:
        vectors = await _space_vectors(space_id, model)
        if vectors is None:
            continue
        keep = (
            np.ones(len(vectors.ids), dtype=bool)
            if space_id in internal_ids
            else ~vectors.internal
        )
        if keep.any():
            ids.append(vectors.ids[keep])
            sims.append(vectors.matrix[keep] @ query_vector)
    if not ids:
        return [], {}
    all_ids = np.concatenate(ids)
    all_sims = np.concatenate(sims)
    order = np.argsort(-all_sims)[:CANDIDATES]
    ranking = [int(all_ids[i]) for i in order]
    return ranking, {int(all_ids[i]): float(all_sims[i]) for i in order}


async def _text_ranking(
    space_ids: list[int], internal_ids: list[int], query: str
) -> list[int]:
    rows = await Entry.raw(
        "SELECT e.id FROM kb_entry e, websearch_to_tsquery('english', {}) q "
        "WHERE e.space_id = ANY({}) AND e.status = 'approved' "
        "AND (e.visibility = 'public' OR e.space_id = ANY({})) "
        "AND to_tsvector('english', e.question || ' ' || e.answer) @@ q "
        "ORDER BY ts_rank_cd(to_tsvector('english', e.question || ' ' || e.answer), q) DESC "
        "LIMIT {}",
        query,
        space_ids,
        internal_ids,
        CANDIDATES,
    )
    return [r["id"] for r in rows]


async def search(
    space_ids: list[int], internal_ids: list[int], query: str, k: int
) -> list[Hit]:
    """The k best approved, unexpired entries across the given spaces.
    Internal entries only come from spaces in internal_ids."""
    query_vector = await embed.embed_query(query)
    model = embed.model_name()
    vector_ranking: list[int] = []
    similarity: dict[int, float] = {}
    if query_vector is not None and model:
        vector_ranking, similarity = await _vector_ranking(
            space_ids, internal_ids, query_vector, model
        )
    text_ranking = await _text_ranking(space_ids, internal_ids, query)

    scores = rrf([r for r in (vector_ranking, text_ranking) if r])
    if not scores:
        return []
    # Fetch a few extra in case some have expired since they were cached
    top = sorted(scores, key=lambda i: scores[i], reverse=True)[: k * 2]
    rows = await Entry.raw(
        "SELECT e.id, e.space_id, s.slug AS space, e.question, e.answer, "
        "COALESCE(e.url, src.url) AS url, e.origin, e.visibility, "
        "src.external_ref AS source, "
        "e.helpful, e.unhelpful, e.updated_at "
        "FROM kb_entry e JOIN kb_space s ON s.id = e.space_id "
        "LEFT JOIN kb_source src ON src.id = e.source_id "
        "WHERE e.id = ANY({}) AND e.status = 'approved' "
        "AND (e.visibility = 'public' OR e.space_id = ANY({})) "
        "AND (e.valid_until IS NULL OR e.valid_until > now())",
        top,
        internal_ids,
    )
    by_id = {r["id"]: r for r in rows}
    in_vectors, in_text = set(vector_ranking), set(text_ranking)
    hits = []
    for entry_id in top:
        row = by_id.get(entry_id)
        if row is None:
            continue
        hits.append(
            Hit(
                entry=row,
                score=scores[entry_id],
                similarity=similarity.get(entry_id),
                matched_by=[
                    name
                    for name, ids in (("semantic", in_vectors), ("text", in_text))
                    if entry_id in ids
                ],
            )
        )
    return hits[:k]


DUPLICATE_CANDIDATES = 10


async def nearest(
    space_id: int, question: str, answer: str, *, include_internal: bool
) -> tuple[int, float] | None:
    """The approved entry in a space whose question is most like this one, for
    duplicate checks. The stored vectors (question and answer together) pick
    the candidates; their questions are then compared with this question
    alone, so the same question with a different answer still counts."""
    model = embed.model_name()
    vectors = await embed.embed_entries([(question, answer)])
    if not vectors or not model:
        return None
    space = await _space_vectors(space_id, model)
    if space is None or not len(space.ids):
        return None
    sims = space.matrix @ np.asarray(vectors[0], dtype=np.float32)
    if not include_internal:
        sims = np.where(space.internal, -np.inf, sims)
    order = [
        i for i in np.argsort(-sims)[:DUPLICATE_CANDIDATES] if np.isfinite(sims[i])
    ]
    top = [int(space.ids[i]) for i in order]
    if not top:
        return None
    rows = await Entry.select(Entry.id, Entry.question).where(Entry.id.is_in(top))
    if not rows:
        return None
    questions = await embed.embed_texts([question] + [r["question"] for r in rows])
    if questions is None:
        return None
    q_sims = questions[1:] @ questions[0]
    best = int(np.argmax(q_sims))
    return int(rows[best]["id"]), float(q_sims[best])


async def nearest_question(
    question: str, others: list[tuple[int, str]]
) -> tuple[int, float] | None:
    """The most similar of some other questions (id, text), by question alone."""
    if not others or not embed.model_name():
        return None
    vectors = await embed.embed_texts([question] + [q for _, q in others])
    if vectors is None:
        return None
    sims = vectors[1:] @ vectors[0]
    best = int(np.argmax(sims))
    return others[best][0], float(sims[best])
