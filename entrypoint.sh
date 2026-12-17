#!/usr/bin/env sh
echo "[entrypoint/INFO] Initialising"
set -eu

# The same image runs the knowledge base when SERVICE=knowledge
if [ "${SERVICE:-nephthys}" = "knowledge" ]; then
  if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
    echo "[entrypoint/INFO] Running knowledge base migrations"
    PICCOLO_CONF=knowledge.piccolo_conf piccolo migrations forwards knowledge --trace
  fi
  echo "[entrypoint/INFO] Starting the knowledge base"
  # Port 3000 inside the container so the image's HEALTHCHECK works for both
  export KB_PORT="${KB_PORT:-3000}"
  export KB_EMBED_CACHE="${KB_EMBED_CACHE:-/app/models/embed}"
  exec knowledge serve
fi

# The web dashboard is built from its own repository. Stop here, rather than
# starting a second copy of the bot
if [ "${SERVICE:-nephthys}" = "dashboard" ]; then
  echo "[entrypoint/ERROR] This image has no dashboard. Deploy it from the nephthys-dashboard repository"
  exit 1
fi

# The trained classifiers are not in the repo. Fetch them from a private place
# (LOCAL_MODEL_URL/faq_model.pkl and LOCAL_MODEL_URL/category_model.pkl).
if [ -n "${LOCAL_MODEL_URL:-}" ]; then
  mkdir -p /app/models
  for model in faq_model.pkl category_model.pkl; do
    if curl -fsSL --max-time 120 "${LOCAL_MODEL_URL%/}/$model" -o "/app/models/$model"; then
      echo "[entrypoint/INFO] Fetched $model"
    else
      rm -f "/app/models/$model"
      echo "[entrypoint/WARN] Could not fetch $model, the local classifiers will be off"
    fi
  done
else
  echo "[entrypoint/WARN] LOCAL_MODEL_URL is not set, the local classifiers will be off"
fi

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  echo "[entrypoint/INFO] Running migrations"
  if [ -z "${DATABASE_URL:-}" ]; then
    echo "[entrypoint/ERROR] DATABASE_URL is not set"
    exit 1
  fi
  piccolo migrations forwards nephthys --trace
  # Sharp without KB_URL runs the knowledge base inside the bot
  # (the same spellings of "on" the bot accepts for SHARP)
  sharp=$(printf '%s' "${SHARP:-}" | tr '[:upper:]' '[:lower:]' | tr -d ' ')
  case "$sharp" in 1|true|t|yes|y|on) sharp=on ;; esac
  if [ "$sharp" = "on" ] && [ -z "${KB_URL:-}" ]; then
    echo "[entrypoint/INFO] Running knowledge base migrations"
    PICCOLO_CONF=knowledge.piccolo_conf piccolo migrations forwards knowledge --trace
  fi
else
  echo "[entrypoint/WARN] NOT running migrations"
fi

echo "[entrypoint/INFO] Starting Nephthys"
exec nephthys
