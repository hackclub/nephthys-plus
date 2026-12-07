import os

from dotenv import load_dotenv

load_dotenv()


def _flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


# Its own database by default. Falls back to Nephthys's DATABASE_URL so a small
# deployment can share one Postgres; every table is prefixed with kb_.
DATABASE_URL = os.environ.get("KB_DATABASE_URL") or os.environ.get("DATABASE_URL")
PORT = int(os.environ.get("KB_PORT") or 3100)
ENVIRONMENT = os.environ.get("KB_ENVIRONMENT") or os.environ.get(
    "ENVIRONMENT", "development"
)

# Semantic search. Off means full-text search only, which needs no model and
# far less memory (the embedding model takes about 500 MB).
EMBEDDINGS = _flag("KB_EMBEDDINGS", True)
EMBED_MODEL = os.environ.get("KB_EMBED_MODEL", "BAAI/bge-base-en-v1.5")
EMBED_CACHE = os.environ.get("KB_EMBED_CACHE") or os.environ.get(
    "LOCAL_CATEGORY_EMBED_CACHE"
)

# A new manual entry this similar to an existing one is refused as a duplicate.
DUPLICATE_SIMILARITY = float(os.environ.get("KB_DUPLICATE_SIMILARITY", 0.92))

MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_SOURCE_ENTRIES = 2000
MAX_QUESTION_CHARS = 1000
MAX_ANSWER_CHARS = 20000


def require_database_url() -> str:
    if not DATABASE_URL:
        raise SystemExit("KB_DATABASE_URL (or DATABASE_URL) is not set")
    return DATABASE_URL
