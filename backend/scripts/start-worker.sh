#!/bin/sh
set -e
for i in $(seq 1 60); do
  curl -sf http://api:8000/api/health >/dev/null && break
  echo "Waiting for API ($i/60)…"; sleep 3
done
exec celery -A app.worker.celery_app worker --loglevel=INFO --concurrency=${WORKER_CONCURRENCY:-4}
