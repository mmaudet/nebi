#!/usr/bin/env bash
# Create nebi/.venv (if missing) with uv and install the locked dependencies: the monorepo packages editable with their dev
# extras, everything else at the version in uv.lock (`uv sync --locked`, which fails when uv.lock is out of date). Needs uv.
# A second run updates the venv and removes nothing that was added to it (Playwright for the page tests, for example).
# NEBI_VENV: use another environment path (CI, other Python versions); PYTHON: interpreter that creates it (uv creates it
# again, empty, when it was made with another one).
# Extra editable packages (e.g. extensions kept in other repos): NEBI_EXTRA_PACKAGES="path/one path/two".
set -euo pipefail
cd "$(dirname "$0")/.."
if ! command -v uv > /dev/null; then
    echo "dev-setup: uv is not installed. See https://docs.astral.sh/uv/getting-started/installation/" >&2
    exit 1
fi
VENV="${NEBI_VENV:-.venv}"
export UV_PROJECT_ENVIRONMENT="$VENV"
SYNC=(--locked --inexact)
if [ -n "${PYTHON:-}" ]; then SYNC+=(--python "$PYTHON"); fi
uv sync "${SYNC[@]}"
for ext in ${NEBI_EXTRA_PACKAGES:-}; do uv pip install -q --python "$VENV/bin/python" -e "$ext"; done
