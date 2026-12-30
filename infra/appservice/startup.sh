#!/bin/bash
# App Service (Linux) startup command for the AzBrief control plane.
# Invoked via siteConfig.appCommandLine: `bash /home/site/wwwroot/startup.sh`.
set -eo pipefail

APP_ROOT="${APP_ROOT:-/home/site/wwwroot}"
cd "$APP_ROOT"

# Vendored Linux wheels (.python_packages/lib/site-packages) MUST precede $PYTHONPATH
# so pre-installed Oryx packages never collide with vendored C extensions (pydantic_core).
export PYTHONPATH="/home/site/wwwroot/.python_packages/lib/site-packages:/home/site/wwwroot${PYTHONPATH:+:$PYTHONPATH}"

# Ensure the triggered WebJob dispatcher remains executable after ZIP extraction.
chmod +x App_Data/jobs/triggered/*/run.sh 2>/dev/null || true

# Single worker: run store, password session store, and rate limiter live in process memory.
exec python -m uvicorn src.main:app \
    --host 0.0.0.0 \
    --port "${PORT:-${WEBSITES_PORT:-8000}}" \
    --proxy-headers \
    --forwarded-allow-ips "*" \
    --timeout-keep-alive 75
