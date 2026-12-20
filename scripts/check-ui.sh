#!/usr/bin/env bash
# Drive the cockpit page in Chromium against the simulator (nebi-cockpit/tests_ui, Playwright). Not part of check.sh,
# which needs no browser. Installs nothing: when Playwright or Chromium is missing it says what to run.
# Arguments go to pytest: `scripts/check-ui.sh --headed` shows the browser, `scripts/check-ui.sh -k fold` picks a test.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="${NEBI_VENV:-$ROOT/.venv}"             # NEBI_VENV: another venv (CI, other Python versions)
PY="$VENV/bin/python"
if [ ! -x "$PY" ]; then
    echo "check-ui: no virtual environment at $VENV. Run scripts/dev-setup.sh first." >&2
    exit 1
fi
if ! "$PY" -c "import playwright" 2> /dev/null; then
    echo "check-ui: Playwright is not installed in $VENV. Run:" >&2
    echo "    (cd \"$ROOT\" && UV_PROJECT_ENVIRONMENT=\"$VENV\" uv sync --locked --extra ui-test)" >&2
    exit 1
fi
LAUNCH_CHECK='
from playwright.sync_api import Error, sync_playwright

with sync_playwright() as p:
    try:
        p.chromium.launch().close()
    except Error as exc:
        raise SystemExit(str(exc))
'
if ! launch_error="$("$PY" -c "$LAUNCH_CHECK" 2>&1)"; then
    echo "check-ui: Chromium does not start for Playwright. If it is not installed yet, run (on Linux add --with-deps):" >&2
    echo "    $PY -m playwright install chromium" >&2
    echo "$launch_error" >&2
    exit 1
fi
cd "$ROOT/nebi-cockpit"
exec "$PY" -m pytest -q --tb=short tests_ui "$@"
