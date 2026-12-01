# One shared fastembed model for the local classifiers, so the category and FAQ
# models don't each load their own copy.
import logging
import os
import threading
from typing import Any

EMBED_MODEL = "BAAI/bge-base-en-v1.5"
_lock = threading.Lock()
_embedders: dict[str, Any] = {}


def get_embedder(name: str = EMBED_MODEL) -> Any:
    with _lock:
        if name not in _embedders:
            from fastembed import TextEmbedding  # pyright: ignore[reportMissingImports]

            _embedders[name] = TextEmbedding(
                name,
                cache_dir=os.environ.get("LOCAL_CATEGORY_EMBED_CACHE") or None,
                threads=1,
            )
        return _embedders[name]


MIN_MEMORY_MB = 768
_CGROUP_LIMITS = (
    "/sys/fs/cgroup/memory.max",
    "/sys/fs/cgroup/memory/memory.limit_in_bytes",
)


def memory_limit_mb() -> float | None:
    """The container's memory limit in MB, or None if there is none we can read."""
    for path in _CGROUP_LIMITS:
        try:
            raw = open(path).read().strip()
        except OSError:
            continue
        if raw.isdigit() and int(raw) < 1 << 60:
            return int(raw) / 1e6
    return None


def enough_memory() -> bool:
    """The local classifiers peak around 520 MB, so they would be OOM-killed in a
    small container and take the whole bot down with them. Stay off instead."""
    try:
        need = float(os.environ.get("LOCAL_CLASSIFIER_MIN_MEMORY_MB", MIN_MEMORY_MB))
    except ValueError:
        need = MIN_MEMORY_MB
    limit = memory_limit_mb()
    if limit is not None and limit < need:
        logging.error(
            f"Local classifiers disabled: container memory limit is {limit:.0f} MB, "
            f"they need about {need:.0f} MB. Raise the limit or set DECISION_BACKEND=jev."
        )
        return False
    return True
