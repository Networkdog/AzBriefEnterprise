#!/bin/bash
# Triggered WebJob entry point (Linux App Service). Kudu starts this file on the
# `schedule` in settings.job; it only dispatches a digest when a schedule occurrence is due
# (SCHEDULE_DISPATCH_ENABLED=true), so it is safe to start every few minutes.
set -eo pipefail

cd /home/site/wwwroot

# Dependencies are vendored into the package (scripts/package_appservice.py); there is no Oryx build.
# Vendored site-packages MUST precede platform PYTHONPATH so pre-installed Oryx packages never shadow
# vendored wheels.
export PYTHONPATH="/home/site/wwwroot/.python_packages/lib/site-packages:/home/site/wwwroot${PYTHONPATH:+:$PYTHONPATH}"

export AZBRIEF_RUNTIME="scheduler-webjob"

exec python -m src.scheduler
