#!/usr/bin/env sh
# Source-checkout launcher for macOS/Linux (the counterpart of
# Start-AI-Account-Hub.bat). Packaged builds do not use this script.
#
# Creates/updates a virtualenv, refreshes the provider discovery report and
# starts the GUI. Dependency installation failures stop the launch with the
# real error; only provider discovery may fail (the GUI can rescan).
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PYTHON=${PYTHON:-python3}
VENV=${AI_HUB_VENV:-"$ROOT/.venv"}

if [ ! -x "$VENV/bin/python" ]; then
  "$PYTHON" -m venv "$VENV"
fi

if "$VENV/bin/python" -m pip --version >/dev/null 2>&1; then
  "$VENV/bin/python" -m pip install --quiet -r "$ROOT/requirements.txt"
elif command -v uv >/dev/null 2>&1; then
  # uv-created environments do not ship pip.
  uv pip install --quiet --python "$VENV/bin/python" -r "$ROOT/requirements.txt"
else
  "$VENV/bin/python" -m ensurepip --upgrade
  "$VENV/bin/python" -m pip install --quiet -r "$ROOT/requirements.txt"
fi

"$VENV/bin/python" "$ROOT/ai_account_hub/core/provider_discovery.py" \
  --write-report --quiet || true

cd "$ROOT"
exec "$VENV/bin/python" -m ai_account_hub
