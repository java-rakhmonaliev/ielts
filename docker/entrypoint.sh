#!/bin/sh
set -e

# Apply DB migrations and create the instructor login (idempotent) on start.
python manage.py migrate --noinput
python manage.py seed_admin || true

# --timeout covers the synchronous AI extraction (~180s) without the worker
# being killed mid-request.
GUNICORN_TIMEOUT="${GUNICORN_TIMEOUT:-240}"
GUNICORN_WORKERS="${GUNICORN_WORKERS:-3}"
exec gunicorn config.wsgi:application \
    --bind 0.0.0.0:8000 \
    --workers "$GUNICORN_WORKERS" \
    --timeout "$GUNICORN_TIMEOUT"
