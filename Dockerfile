FROM python:3.13-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ADD . /app

WORKDIR /app

RUN apt-get update
RUN apt-get install -y curl libatomic1

RUN uv python install
RUN uv sync --frozen --extra local-classifier

# The local classifiers (DECISION_BACKEND=local): trained models ship in the
# image, and the bge embedding model is downloaded now so the first message
# doesn't wait on the network.
ENV FAQ_MODEL_PATH=/app/models/faq_model.pkl
ENV LOCAL_CATEGORY_MODEL_PATH=/app/models/category_model.pkl
ENV LOCAL_CATEGORY_EMBED_CACHE=/app/models/embed
RUN uv run --no-sync python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-base-en-v1.5', cache_dir='/app/models/embed')"

EXPOSE 3000

ENV PATH="/app/.venv/bin:$PATH"

CMD ["./entrypoint.sh"]

HEALTHCHECK --start-period=5s CMD curl --fail http://localhost:3000/health | grep -E '"healthy":\s*true' || exit 1
