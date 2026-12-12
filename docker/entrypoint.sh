#!/bin/sh
set -e

# Apply DB migrations and create the instructor login (idempotent) on start.
python manage.py migrate --noinput
python manage.py seed_admin || true

# Threaded workers (gthread) rather than sync: a slow, large audio/PDF upload
# ties up only one thread, and — crucially on this 1 GB box — the worker keeps
# heart-beating the arbiter during the upload, so it is never murdered
# mid-request (which showed up as a 500 / "SIGKILL, perhaps out of memory" when
# adding a listening test). Two processes instead of three also leaves real
# memory headroom so the box stops swap-thrashing under load.
#
# --timeout also covers the synchronous AI extraction (~180s).
GUNICORN_TIMEOUT="${GUNICORN_TIMEOUT:-300}"
GUNICORN_WORKERS="${GUNICORN_WORKERS:-2}"
GUNICORN_THREADS="${GUNICORN_THREADS:-16}"
exec gunicorn config.wsgi:application \
    --bind "0.0.0.0:${PORT:-8080}" \
    --worker-class gthread \
    --workers "$GUNICORN_WORKERS" \
    --threads "$GUNICORN_THREADS" \
    --timeout "$GUNICORN_TIMEOUT" \
    --worker-tmp-dir /dev/shm \
    --max-requests 400 \
    --max-requests-jitter 40
