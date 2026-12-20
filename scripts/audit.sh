#!/usr/bin/env bash
# Look up every package of uv.lock in PyPI's advisories, for every platform and Python version the lock covers, whatever
# machine runs it. Fails on any advisory. Needs uv and the network, so it is not part of check.sh: CI runs it on every push
# and pull request, and once a week.
set -euo pipefail
cd "$(dirname "$0")/.."
PYLOCK="$(mktemp -d)"
trap 'rm -rf "$PYLOCK"' EXIT
# pip-audit reads a pylock.toml whole. From a requirements.txt it would skip the lines meant for another machine.
uv export --locked --all-packages --all-extras --all-groups --no-emit-workspace --format pylock.toml --quiet -o "$PYLOCK/pylock.toml"
uv run --isolated --locked --only-group audit pip-audit --strict --locked "$PYLOCK"
