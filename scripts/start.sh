#!/bin/sh
# Container entrypoint: migrate, then serve (API + in-process worker + built UI).
set -e
cd /app/backend
alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-7860}" --proxy-headers --forwarded-allow-ips='*'
