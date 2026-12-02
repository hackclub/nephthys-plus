#!/usr/bin/env sh
echo "[entrypoint/INFO] Initialising"
set -eu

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
else
  echo "[entrypoint/WARN] NOT running migrations"
fi

echo "[entrypoint/INFO] Starting Nephthys"
exec nephthys
