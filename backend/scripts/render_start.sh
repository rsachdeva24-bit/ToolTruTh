#!/bin/sh
set -eu
# Keep file URLs on the public service, including after attaching a custom domain.
if [ -z "${PUBLIC_API_URL:-}" ] && [ -n "${RENDER_EXTERNAL_URL:-}" ]; then
  export PUBLIC_API_URL="$RENDER_EXTERNAL_URL"
fi
python seed_admin.py
exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}"
