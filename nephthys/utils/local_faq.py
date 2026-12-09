# Local FAQ matcher. Loads a TF-IDF (+ bge embeddings, for v2 models) + logistic regression model from
# FAQ_MODEL_PATH (trained on FAQ questions and the "none" class) and returns the
# FAQ entry it predicts, or None when there is no model or it is not confident.
# Only load a model file you trust: pickle runs code on load.
import asyncio
import logging
import os
import pickle
from typing import Any

from nephthys.utils.local_embed import enough_memory
from nephthys.utils.local_embed import get_embedder
from nephthys.utils.scrub import correct_typos
from nephthys.utils.scrub import scrub
from nephthys.utils.scrub import vocab_words

DEFAULT_THRESHOLD = 0.45
_model: dict[str, Any] | None = None
_load_failed = False


def _threshold() -> float:
    raw = os.environ.get("FAQ_MODEL_THRESHOLD")
    if raw is None:
        return DEFAULT_THRESHOLD
    try:
        return float(raw)
    except ValueError:
        logging.error(f"Invalid FAQ_MODEL_THRESHOLD={raw!r}; using {DEFAULT_THRESHOLD}")
        return DEFAULT_THRESHOLD


def _load() -> dict[str, Any] | None:
    global _model, _load_failed
    if _model is not None or _load_failed:
        return _model
    path = os.environ.get("FAQ_MODEL_PATH")
    if not path:
        _load_failed = True
        return None
    if not enough_memory():
        _load_failed = True
        return None
    try:
        with open(path, "rb") as f:
            _model = pickle.load(f)
        logging.info(f"Loaded local FAQ model from {path}")
    except Exception:
        logging.error("Failed to load local FAQ model", exc_info=True)
        _load_failed = True
    return _model


def _predict(model: dict[str, Any], text: str) -> tuple[str, float]:
    if model.get("scrub"):
        if "_words" not in model:
            model["_words"] = vocab_words(model["tfidf"], model.get("terms", ()))
        text = correct_typos(scrub(text), model["_words"])
    x = model["tfidf"].transform([text])
    if model.get("embed"):
        # v2 models add bge embeddings to the TF-IDF features
        import numpy as np
        import scipy.sparse as sp  # pyright: ignore[reportMissingImports]

        emb = np.array(
            list(get_embedder(model["embed"]).embed([text])), dtype=np.float32
        )
        emb = emb / np.linalg.norm(emb, axis=1, keepdims=True)
        x = sp.hstack([x, sp.csr_matrix(emb)]).tocsr()
    probs = model["clf"].predict_proba(x)[0]
    top = int(probs.argmax())
    return str(model["clf"].classes_[top]), float(probs[top])


async def local_faq_question(text: str) -> str | None:
    """The FAQ question the local model picks, or None (no match, low confidence, or no model)."""
    model = await asyncio.to_thread(_load)
    if model is None:
        return None
    try:
        label, confidence = await asyncio.to_thread(_predict, model, text)
    except Exception:
        logging.error("Local FAQ prediction failed", exc_info=True)
        return None
    if label == "none" or confidence < _threshold():
        return None
    return label
