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
# They're pickles, and loading a pickle runs whatever is inside it, so each one
# must match its pinned SHA-256 (FAQ_MODEL_SHA256, CATEGORY_MODEL_SHA256).
if [ -n "${LOCAL_MODEL_URL:-}" ]; then
  mkdir -p /app/models
  for model in faq_model.pkl category_model.pkl; do
    case "$model" in
      faq_model.pkl) pinned="${FAQ_MODEL_SHA256:-}" ;;
      category_model.pkl) pinned="${CATEGORY_MODEL_SHA256:-}" ;;
    esac
    if [ -z "$pinned" ]; then
      rm -f "/app/models/$model"
      echo "[entrypoint/WARN] No SHA-256 pinned for $model, the local classifiers will be off"
    elif ! curl -fsSL --proto =https --max-time 120 "${LOCAL_MODEL_URL%/}/$model" -o "/app/models/$model"; then
      rm -f "/app/models/$model"
      echo "[entrypoint/WARN] Could not fetch $model, the local classifiers will be off"
    elif ! echo "$pinned  /app/models/$model" | sha256sum -c --status; then
      rm -f "/app/models/$model"
      echo "[entrypoint/ERROR] $model doesn't match its pinned SHA-256, refusing to load it"
    else
      echo "[entrypoint/INFO] Fetched $model"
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
