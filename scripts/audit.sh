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
# Advisories that cannot reach nebi and have no fixed release yet, each with why. The bump to a fixed release drops its line.
# - CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9), pillow up to 13.0.0: ImageMath's integer division and modulo crash the process on
#   INT32_MIN by -1. No package of nebi calls ImageMath, and no fixed pillow was out on 2026-12-22.
IGNORED=(--ignore-vuln CVE-2026-137940)
uv run --isolated --locked --only-group audit pip-audit --strict --locked "${IGNORED[@]}" "$PYLOCK"
